from __future__ import annotations

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import flt

from cheques.cheques.cheque_management.utils import (
	ChequeMgmtError,
	get_company_cheque_accounts,
	get_party_ap,
	get_party_ar,
	get_cheque_settings,
	make_journal_entry,
	sum_amounts,
)


class ChequeEntry(Document):
	def validate(self):
		self._ensure_settings()
		self._validate_blocks()
		self._validate_invoice_allocations()
		self._validate_duplicate_cheque_numbers()

	def _ensure_settings(self):
		# Throws if missing
		get_company_cheque_accounts(self.company)

	def _validate_blocks(self):
		entry_type = (self.entry_type or "").strip()

		# Enforce "separate blocks" by ensuring irrelevant parties are empty
		if entry_type == "Receive Incoming Cheque":
			if not self.customer:
				raise ChequeMgmtError(_("Customer is required for Receive Incoming Cheque."))
			if self.supplier or self.endorse_supplier:
				raise ChequeMgmtError(_("Supplier / Endorse Supplier must be empty for Receive Incoming Cheque."))
			if not (self.get("cheque_lines") or []):
				raise ChequeMgmtError(_("At least one Cheque Line is required."))

			cs = get_cheque_settings(self.company)
			if cs.cheque_image_required:
				for row in self.get("cheque_lines"):
					if not row.cheque_image:
						raise ChequeMgmtError(_("Cheque Image is required for all cheque lines."))

		elif entry_type == "Issue Outgoing Cheque":
			if not self.supplier:
				raise ChequeMgmtError(_("Supplier is required for Issue Outgoing Cheque."))
			if self.customer or self.endorse_supplier:
				raise ChequeMgmtError(_("Customer / Endorse Supplier must be empty for Issue Outgoing Cheque."))
			if not (self.get("issue_cheque_lines") or []):
				raise ChequeMgmtError(_("At least one Cheque Line is required."))

			cs = get_cheque_settings(self.company)
			if cs.cheque_image_required:
				for row in self.get("issue_cheque_lines"):
					if not row.cheque_image:
						raise ChequeMgmtError(_("Cheque Image is required for all cheque lines."))

		elif entry_type == "Endorse Existing Incoming Cheques":
			if not self.endorse_supplier:
				raise ChequeMgmtError(_("Endorse To Supplier is required for Endorse Existing Incoming Cheques."))
			if self.customer or self.supplier:
				raise ChequeMgmtError(_("Customer / Supplier must be empty for Endorse Existing Incoming Cheques."))
			picks = self.get("endorse_pick_list") or []
			if not picks:
				raise ChequeMgmtError(_("At least one Cheque must be selected for endorsement."))

			total = 0.0
			for row in picks:
				if not row.cheque:
					raise ChequeMgmtError(_("Each endorsement row must have a Cheque."))
				ch = frappe.get_doc("Cheque", row.cheque)
				if ch.company != self.company:
					raise ChequeMgmtError(_("All endorsed cheques must belong to the same Company."))
				if ch.cheque_type != "Incoming":
					raise ChequeMgmtError(_("Only Incoming cheques can be endorsed."))
				if ch.status != "In Safe":
					raise ChequeMgmtError(_("Only cheques with Status = In Safe can be endorsed."))
				if ch.cheque_origin == "Endorsed" or ch.status.startswith("Endorsed"):
					raise ChequeMgmtError(_("Cheque {0} is already endorsed.").format(ch.cheque_no))
				total += flt(ch.amount)

			self.endorsement_total_amount = flt(total)

		else:
			raise ChequeMgmtError(_("Entry Type is required."))

	def _validate_invoice_allocations(self):
		"""For incoming cheques, force allocation to outstanding Sales Invoices so invoices are settled at receipt."""
		if (self.entry_type or "").strip() != "Receive Incoming Cheque":
			return

		total = flt(sum_amounts(self.get("cheque_lines") or []))
		allocs = self.get("invoice_allocations") or []

		# Backward compatibility: if single Sales Invoice is provided, auto-create a single allocation row
		if not allocs and self.sales_invoice:
			self.append(
				"invoice_allocations",
				{"sales_invoice": self.sales_invoice, "allocated_amount": total},
			)
			allocs = self.get("invoice_allocations") or []

		if not allocs:
			raise ChequeMgmtError(_("Invoice Allocations are required to settle Sales Invoices on receipt."))

		# Validate allocations sum equals total cheque amount
		total_alloc = 0.0
		for row in allocs:
			amt = flt(getattr(row, "allocated_amount", 0))
			if not (row.sales_invoice or "").strip():
				raise ChequeMgmtError(_("Each allocation row must have a Sales Invoice."))
			if amt <= 0:
				raise ChequeMgmtError(_("Allocated Amount must be greater than zero."))
			total_alloc += amt

		if flt(total_alloc) != flt(total):
			raise ChequeMgmtError(
				_("Allocated total ({0}) must equal cheque total ({1}).").format(flt(total_alloc), flt(total))
			)

		# Validate invoices are outstanding and belong to same customer/company
		for row in allocs:
			inv = (row.sales_invoice or "").strip()
			amt = flt(getattr(row, "allocated_amount", 0))
			meta = frappe.db.get_value(
				"Sales Invoice",
				inv,
				["company", "customer", "docstatus", "outstanding_amount"],
				as_dict=True,
			)
			if not meta:
				raise ChequeMgmtError(_("Sales Invoice {0} not found.").format(inv))
			if meta.company != self.company:
				raise ChequeMgmtError(_("Sales Invoice {0} company must match Cheque Entry company.").format(inv))
			if meta.customer != self.customer:
				raise ChequeMgmtError(_("Sales Invoice {0} customer must match Cheque Entry customer.").format(inv))
			if int(meta.docstatus or 0) != 1:
				raise ChequeMgmtError(_("Sales Invoice {0} must be submitted.").format(inv))
			outstanding = flt(meta.outstanding_amount)
			if outstanding <= 0:
				raise ChequeMgmtError(_("Sales Invoice {0} has no outstanding amount.").format(inv))
			if flt(amt) > outstanding:
				raise ChequeMgmtError(
					_("Allocated Amount {0} cannot exceed outstanding {1} for Sales Invoice {2}.").format(
						flt(amt), outstanding, inv
					)
				)

	def _validate_duplicate_cheque_numbers(self):
		cs = get_cheque_settings(self.company)
		if cs.allow_duplicate_cheque_no:
			return

		def _check_rows(rows):
			seen = set()
			for r in rows:
				no = (r.cheque_no or "").strip()
				if not no:
					continue
				if no in seen:
					raise ChequeMgmtError(_("Duplicate Cheque No {0} in this entry.").format(no))
				seen.add(no)
				if frappe.db.exists("Cheque", {"company": self.company, "cheque_no": no}):
					raise ChequeMgmtError(_("Cheque No {0} already exists for this company.").format(no))

		if self.entry_type == "Receive Incoming Cheque":
			_check_rows(self.get("cheque_lines") or [])
		elif self.entry_type == "Issue Outgoing Cheque":
			_check_rows(self.get("issue_cheque_lines") or [])

	def on_submit(self):
		entry_type = (self.entry_type or "").strip()
		accounts = get_company_cheque_accounts(self.company)

		if entry_type == "Receive Incoming Cheque":
			total = sum_amounts(self.get("cheque_lines") or [])
			ar = get_party_ar(self.company, self.customer)

			allocs = self.get("invoice_allocations") or []
			lines = [{"account": accounts.incoming_safe_account, "debit_in_account_currency": total}]
			if allocs:
				for row in allocs:
					amt = flt(getattr(row, "allocated_amount", 0))
					if amt <= 0:
						continue
					lines.append(
						{
							"account": ar,
							"party_type": "Customer",
							"party": self.customer,
							"credit_in_account_currency": amt,
							"reference_type": "Sales Invoice",
							"reference_name": row.sales_invoice,
						}
					)
			else:
				# Fallback (should not happen if validate runs), keep behavior as single AR credit
				lines.append(
					{
						"account": ar,
						"party_type": "Customer",
						"party": self.customer,
						"credit_in_account_currency": total,
					}
				)

			je = make_journal_entry(
				company=self.company,
				posting_date=self.posting_date,
				user_remark=f"Cheque Entry {self.name}: Receive Incoming Cheques",
				lines=lines,
			)

			for row in self.get("cheque_lines") or []:
				ch = frappe.new_doc("Cheque")
				ch.flags.created_by_cheque_entry = True
				ch.company = self.company
				ch.cheque_no = row.cheque_no
				ch.cheque_type = "Incoming"
				ch.cheque_origin = "Received"
				ch.status = "In Safe"
				ch.posting_date = self.posting_date
				ch.due_date = row.due_date
				ch.amount = row.amount
				ch.bank_name = row.bank_name
				ch.drawer_name = row.drawer_name
				ch.cheque_image = row.cheque_image
				ch.customer = self.customer
				ch.bank_account = accounts.default_bank_account
				ch.source_entry = self.name
				ch.last_journal_entry = je.name
				ch.add_action_log("Received", journal_entry=je.name, notes=self.remarks)
				ch.insert(ignore_permissions=True)

		elif entry_type == "Issue Outgoing Cheque":
			total = sum_amounts(self.get("issue_cheque_lines") or [])
			ap = get_party_ap(self.company, self.supplier)

			je = make_journal_entry(
				company=self.company,
				posting_date=self.posting_date,
				user_remark=f"Cheque Entry {self.name}: Issue Outgoing Cheques",
				lines=[
					{
						"account": ap,
						"party_type": "Supplier",
						"party": self.supplier,
						"debit_in_account_currency": total,
					},
					{"account": accounts.outgoing_pdc_account, "credit_in_account_currency": total},
				],
			)

			for row in self.get("issue_cheque_lines") or []:
				ch = frappe.new_doc("Cheque")
				ch.flags.created_by_cheque_entry = True
				ch.company = self.company
				ch.cheque_no = row.cheque_no
				ch.cheque_type = "Outgoing"
				ch.cheque_origin = "Issued"
				ch.status = "Issued"
				ch.posting_date = self.posting_date
				ch.due_date = row.due_date
				ch.amount = row.amount
				ch.bank_name = row.bank_name
				ch.drawer_name = row.drawer_name
				ch.cheque_image = row.cheque_image
				ch.supplier = self.supplier
				ch.bank_account = accounts.default_bank_account
				ch.source_entry = self.name
				ch.last_journal_entry = je.name
				ch.add_action_log("Issued", journal_entry=je.name, notes=self.remarks)
				ch.insert(ignore_permissions=True)

		elif entry_type == "Endorse Existing Incoming Cheques":
			picks = self.get("endorse_pick_list") or []
			total = sum_amounts([frappe.get_doc("Cheque", r.cheque) for r in picks], field="amount")
			ap = get_party_ap(self.company, self.endorse_supplier)

			je = make_journal_entry(
				company=self.company,
				posting_date=self.posting_date,
				user_remark=f"Cheque Entry {self.name}: Endorse Incoming Cheques",
				lines=[
					{
						"account": ap,
						"party_type": "Supplier",
						"party": self.endorse_supplier,
						"debit_in_account_currency": total,
					},
					{"account": accounts.incoming_safe_account, "credit_in_account_currency": total},
				],
			)

			for row in picks:
				ch = frappe.get_doc("Cheque", row.cheque)
				ch.flags.updated_by_system = True
				ch.cheque_origin = "Endorsed"
				ch.status = "Endorsed"
				ch.endorsed_to_supplier = self.endorse_supplier
				ch.original_customer = ch.customer
				ch.customer = None
				ch.last_journal_entry = je.name
				ch.source_entry = self.name
				ch.add_action_log("Endorsed", journal_entry=je.name, notes=self.remarks)
				ch.save(ignore_permissions=True)

		else:
			raise ChequeMgmtError(_("Invalid Entry Type."))


