from __future__ import annotations

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import flt

from cheques.cheques.cheque_management.utils import (
	ChequeMgmtError,
	close_todos,
	get_company_cheque_accounts,
	get_party_ap,
	get_party_ar,
	make_journal_entry,
)


class ChequeOperations(Document):
	def validate(self):
		# basic config check
		get_company_cheque_accounts(self.company)
		accounts = get_company_cheque_accounts(self.company)
		if not self.bank_account:
			self.bank_account = accounts.default_bank_account
		if not self.cash_account:
			self.cash_account = accounts.default_cash_account

	def on_submit(self):
		ch = frappe.get_doc("Cheque", self.cheque)
		if ch.company != self.company:
			raise ChequeMgmtError(_("Cheque Company must match Operation Company."))

		accounts = get_company_cheque_accounts(self.company)
		operation = (self.operation_type or "").strip()
		je = None

		# Defaults for accounts
		if not self.bank_account:
			self.bank_account = accounts.default_bank_account
		if not self.cash_account:
			self.cash_account = accounts.default_cash_account

		# --- Incoming cheque operations ---
		if ch.cheque_type == "Incoming":
			if operation == "Deposit to Bank":
				self._assert_status(ch, {"In Safe"})
				je = make_journal_entry(
					company=self.company,
					posting_date=self.posting_date,
					user_remark=f"Cheque Operations {self.name}: Deposit to Bank",
					lines=[
						{"account": accounts.under_collection_account, "debit_in_account_currency": ch.amount},
						{"account": accounts.incoming_safe_account, "credit_in_account_currency": ch.amount},
					],
				)
				ch.status = "Under Collection"
				ch.deposited_on = self.posting_date

			elif operation == "Clear via Bank":
				self._assert_status(ch, {"Under Collection"})
				if not self.bank_account:
					raise ChequeMgmtError(_("Bank Account is required."))
				je = make_journal_entry(
					company=self.company,
					posting_date=self.posting_date,
					user_remark=f"Cheque Operations {self.name}: Clear via Bank",
					lines=[
						{"account": self.bank_account, "debit_in_account_currency": ch.amount},
						{"account": accounts.under_collection_account, "credit_in_account_currency": ch.amount},
					],
				)
				ch.status = "Cleared"
				ch.cleared_on = self.posting_date

			elif operation == "Clear Direct":
				self._assert_status(ch, {"In Safe", "Under Collection"})
				target = (self.clear_to or "").strip()
				if target not in {"Cash", "Bank"}:
					raise ChequeMgmtError(_("Cash / Bank must be selected for Clear Direct."))
				debit_account = self.cash_account if target == "Cash" else self.bank_account
				if not debit_account:
					raise ChequeMgmtError(_("A {0} account is required.").format(target))

				credit_account = (
					accounts.incoming_safe_account if ch.status == "In Safe" else accounts.under_collection_account
				)
				je = make_journal_entry(
					company=self.company,
					posting_date=self.posting_date,
					user_remark=f"Cheque Operations {self.name}: Clear Direct ({target})",
					lines=[
						{"account": debit_account, "debit_in_account_currency": ch.amount},
						{"account": credit_account, "credit_in_account_currency": ch.amount},
					],
				)
				ch.status = "Cleared"
				ch.cleared_on = self.posting_date

			elif operation == "Mark Returned":
				self._assert_status(ch, {"In Safe", "Under Collection"})
				if not ch.customer:
					raise ChequeMgmtError(_("Customer is required on Incoming cheque to mark returned."))
				ar = get_party_ar(self.company, ch.customer)
				credit_account = (
					accounts.incoming_safe_account if ch.status == "In Safe" else accounts.under_collection_account
				)
				je = make_journal_entry(
					company=self.company,
					posting_date=self.posting_date,
					user_remark=f"Cheque Operations {self.name}: Mark Returned",
					lines=[
						{
							"account": ar,
							"party_type": "Customer",
							"party": ch.customer,
							"debit_in_account_currency": ch.amount,
						},
						{"account": credit_account, "credit_in_account_currency": ch.amount},
					],
				)
				ch.status = "Returned"
				ch.returned_on = self.posting_date

			elif operation == "Collect from Customer":
				self._assert_status(ch, {"Returned"})
				if not ch.customer:
					raise ChequeMgmtError(_("Customer is required on Returned cheque."))
				amount = flt(self.operation_amount)
				if amount <= 0:
					raise ChequeMgmtError(_("Amount must be greater than zero."))
				if amount > flt(ch.remaining_amount):
					raise ChequeMgmtError(_("Amount cannot exceed remaining amount."))
				target = (self.clear_to or "").strip()
				if target not in {"Cash", "Bank"}:
					raise ChequeMgmtError(_("Cash / Bank must be selected for collection."))
				debit_account = self.cash_account if target == "Cash" else self.bank_account
				if not debit_account:
					raise ChequeMgmtError(_("A {0} account is required.").format(target))
				ar = get_party_ar(self.company, ch.customer)
				je = make_journal_entry(
					company=self.company,
					posting_date=self.posting_date,
					user_remark=f"Cheque Operations {self.name}: Collect from Customer ({target})",
					lines=[
						{"account": debit_account, "debit_in_account_currency": amount},
						{
							"account": ar,
							"party_type": "Customer",
							"party": ch.customer,
							"credit_in_account_currency": amount,
						},
					],
				)
				ch.collected_amount = flt(ch.collected_amount) + amount
				if flt(ch.remaining_amount) - amount <= 0:
					ch.status = "Cleared"
					ch.cleared_on = self.posting_date

			elif operation == "Settle by Asset":
				self._assert_status(ch, {"Returned"})
				if not ch.customer:
					raise ChequeMgmtError(_("Customer is required on Returned cheque."))
				if not self.asset_account:
					raise ChequeMgmtError(_("Asset Account is required."))
				ar = get_party_ar(self.company, ch.customer)
				je = make_journal_entry(
					company=self.company,
					posting_date=self.posting_date,
					user_remark=f"Cheque Operations {self.name}: Settle by Asset",
					lines=[
						{"account": self.asset_account, "debit_in_account_currency": ch.amount},
						{
							"account": ar,
							"party_type": "Customer",
							"party": ch.customer,
							"credit_in_account_currency": ch.amount,
						},
					],
				)
				ch.status = "Settled by Asset"

			elif operation == "Cancel":
				self._assert_status(ch, {"In Safe"})
				if not ch.customer:
					raise ChequeMgmtError(_("Customer is required on Incoming cheque to cancel."))
				ar = get_party_ar(self.company, ch.customer)
				je = make_journal_entry(
					company=self.company,
					posting_date=self.posting_date,
					user_remark=f"Cheque Operations {self.name}: Cancel Incoming",
					lines=[
						{
							"account": ar,
							"party_type": "Customer",
							"party": ch.customer,
							"debit_in_account_currency": ch.amount,
						},
						{"account": accounts.incoming_safe_account, "credit_in_account_currency": ch.amount},
					],
				)
				ch.status = "Cancelled"

			elif operation == "Mark Replaced":
				self._assert_status(ch, {"In Safe", "Under Collection", "Returned"})
				ch.status = "Replaced"

			elif operation == "Mark Endorsed Settled":
				self._assert_status(ch, {"Endorsed"})
				ch.status = "Endorsed Settled"

			elif operation == "Mark Endorsed Returned":
				self._assert_status(ch, {"Endorsed"})
				if not ch.endorsed_to_supplier:
					raise ChequeMgmtError(_("Endorsed To Supplier is required on endorsed cheque."))
				ap = get_party_ap(self.company, ch.endorsed_to_supplier)
				je = make_journal_entry(
					company=self.company,
					posting_date=self.posting_date,
					user_remark=f"Cheque Operations {self.name}: Endorsed Returned",
					lines=[
						{"account": accounts.incoming_safe_account, "debit_in_account_currency": ch.amount},
						{
							"account": ap,
							"party_type": "Supplier",
							"party": ch.endorsed_to_supplier,
							"credit_in_account_currency": ch.amount,
						},
					],
				)
				ch.status = "Endorsed Returned"
				ch.returned_on = self.posting_date

			elif operation == "Settle Supplier After Endorsed Return":
				self._assert_status(ch, {"Endorsed Returned"})
				if not ch.endorsed_to_supplier:
					raise ChequeMgmtError(_("Endorsed To Supplier is required."))
				target = (self.clear_to or "").strip()
				if target not in {"Cash", "Bank"}:
					raise ChequeMgmtError(_("Cash / Bank must be selected for supplier settlement."))
				pay_account = self.cash_account if target == "Cash" else self.bank_account
				amount = flt(self.operation_amount) or flt(ch.amount)
				if amount <= 0:
					raise ChequeMgmtError(_("Amount must be greater than zero."))
				if amount > flt(ch.endorsement_supplier_remaining_amount):
					raise ChequeMgmtError(_("Amount cannot exceed supplier remaining amount."))
				ap = get_party_ap(self.company, ch.endorsed_to_supplier)
				je = make_journal_entry(
					company=self.company,
					posting_date=self.posting_date,
					user_remark=f"Cheque Operations {self.name}: Settle Supplier After Endorsed Return ({target})",
					lines=[
						{
							"account": ap,
							"party_type": "Supplier",
							"party": ch.endorsed_to_supplier,
							"debit_in_account_currency": amount,
						},
						{"account": pay_account, "credit_in_account_currency": amount},
					],
				)
				ch.endorsement_supplier_paid_amount = flt(ch.endorsement_supplier_paid_amount) + amount

			elif operation == "Convert to Customer Debt":
				self._assert_status(ch, {"Endorsed Returned"})
				if flt(ch.endorsement_supplier_remaining_amount) > 0:
					raise ChequeMgmtError(_("Supplier must be fully settled before converting claim to customer debt."))
				if not ch.original_customer:
					raise ChequeMgmtError(_("Original Customer is required to convert to customer debt."))
				ar = get_party_ar(self.company, ch.original_customer)
				je = make_journal_entry(
					company=self.company,
					posting_date=self.posting_date,
					user_remark=f"Cheque Operations {self.name}: Convert to Customer Debt",
					lines=[
						{
							"account": ar,
							"party_type": "Customer",
							"party": ch.original_customer,
							"debit_in_account_currency": ch.amount,
						},
						{"account": accounts.incoming_safe_account, "credit_in_account_currency": ch.amount},
					],
				)
				ch.customer = ch.original_customer
				ch.original_customer = None
				ch.endorsed_to_supplier = None
				ch.cheque_origin = "Received"
				ch.status = "Returned"

			elif operation == "Create Installment Plan":
				self._assert_status(ch, {"Returned", "Endorsed Returned"})
				plan = self._create_installment_plan_for_cheque(ch)
				self.created_installment_plan = plan.name
				ch.status = "Installment Active"

			else:
				raise ChequeMgmtError(_("Operation Type {0} is not allowed for Incoming cheques.").format(operation))

		# --- Outgoing cheque operations ---
		elif ch.cheque_type == "Outgoing":
			if operation == "Pay Outgoing":
				self._assert_status(ch, {"Issued", "Due"})
				target = (self.clear_to or "").strip()
				if target not in {"Cash", "Bank"}:
					raise ChequeMgmtError(_("Cash / Bank must be selected for payment."))
				pay_account = self.cash_account if target == "Cash" else self.bank_account
				je = make_journal_entry(
					company=self.company,
					posting_date=self.posting_date,
					user_remark=f"Cheque Operations {self.name}: Pay Outgoing ({target})",
					lines=[
						{"account": accounts.outgoing_pdc_account, "debit_in_account_currency": ch.amount},
						{"account": pay_account, "credit_in_account_currency": ch.amount},
					],
				)
				ch.status = "Paid"
				ch.cleared_on = self.posting_date

			elif operation == "Outgoing Returned":
				self._assert_status(ch, {"Issued", "Due"})
				if not ch.supplier:
					raise ChequeMgmtError(_("Supplier is required on Outgoing cheque."))
				ap = get_party_ap(self.company, ch.supplier)
				je = make_journal_entry(
					company=self.company,
					posting_date=self.posting_date,
					user_remark=f"Cheque Operations {self.name}: Outgoing Returned",
					lines=[
						{"account": accounts.outgoing_pdc_account, "debit_in_account_currency": ch.amount},
						{
							"account": ap,
							"party_type": "Supplier",
							"party": ch.supplier,
							"credit_in_account_currency": ch.amount,
						},
					],
				)
				ch.status = "Returned"
				ch.returned_on = self.posting_date

			elif operation == "Settle Supplier After Return":
				self._assert_status(ch, {"Returned"})
				if not ch.supplier:
					raise ChequeMgmtError(_("Supplier is required on Outgoing cheque."))
				target = (self.clear_to or "").strip()
				if target not in {"Cash", "Bank"}:
					raise ChequeMgmtError(_("Cash / Bank must be selected for supplier settlement."))
				pay_account = self.cash_account if target == "Cash" else self.bank_account
				amount = flt(self.operation_amount) or flt(ch.amount)
				if amount != flt(ch.amount):
					raise ChequeMgmtError(_("This operation currently requires full settlement amount equal to cheque amount."))
				ap = get_party_ap(self.company, ch.supplier)
				je = make_journal_entry(
					company=self.company,
					posting_date=self.posting_date,
					user_remark=f"Cheque Operations {self.name}: Settle Supplier After Return ({target})",
					lines=[
						{
							"account": ap,
							"party_type": "Supplier",
							"party": ch.supplier,
							"debit_in_account_currency": amount,
						},
						{"account": pay_account, "credit_in_account_currency": amount},
					],
				)
				ch.status = "Paid"
				ch.cleared_on = self.posting_date

			elif operation == "Create Installment Plan":
				self._assert_status(ch, {"Returned"})
				plan = self._create_installment_plan_for_cheque(ch)
				self.created_installment_plan = plan.name
				ch.status = "Installment Active"

			elif operation == "Cancel":
				self._assert_status(ch, {"Issued"})
				if not ch.supplier:
					raise ChequeMgmtError(_("Supplier is required on Outgoing cheque."))
				ap = get_party_ap(self.company, ch.supplier)
				je = make_journal_entry(
					company=self.company,
					posting_date=self.posting_date,
					user_remark=f"Cheque Operations {self.name}: Cancel Outgoing",
					lines=[
						{"account": accounts.outgoing_pdc_account, "debit_in_account_currency": ch.amount},
						{
							"account": ap,
							"party_type": "Supplier",
							"party": ch.supplier,
							"credit_in_account_currency": ch.amount,
						},
					],
				)
				ch.status = "Cancelled"

			else:
				raise ChequeMgmtError(_("Operation Type {0} is not allowed for Outgoing cheques.").format(operation))

		else:
			raise ChequeMgmtError(_("Invalid Cheque Type."))

		# Persist JE reference + update cheque register (system only)
		ch.flags.updated_by_system = True
		ch.last_operation = self.name
		if je:
			self.created_journal_entry = je.name
			ch.last_journal_entry = je.name
		ch.add_action_log(operation, journal_entry=(je.name if je else None), notes=self.reason)
		ch.save(ignore_permissions=True)

		# Close ToDos when cheque is resolved
		if ch.status in {"Cleared", "Returned", "Installment Active", "Replaced", "Settled by Asset", "Cancelled", "Paid", "Endorsed Returned", "Endorsed Settled"}:
			close_todos("Cheque", ch.name)

	def _assert_status(self, cheque, allowed: set[str]):
		if cheque.status not in allowed:
			raise ChequeMgmtError(
				_("Operation {0} not allowed when Cheque status is {1}.").format(
					self.operation_type, cheque.status
				)
			)

	def _create_installment_plan_for_cheque(self, cheque):
		plan_for = "Customer" if cheque.cheque_type == "Incoming" else "Supplier"
		if cheque.status == "Endorsed Returned":
			plan_for = "Supplier"

		plan = frappe.new_doc("Cheque Installment Plan")
		plan.company = self.company
		plan.related_cheque = cheque.name
		plan.plan_for = plan_for
		plan.total_amount = cheque.amount
		plan.remaining_amount = cheque.amount
		plan.plan_type = "Manual"
		plan.plan_status = "Active"
		if plan_for == "Customer":
			plan.party_customer = cheque.customer
		else:
			plan.party_supplier = cheque.supplier or cheque.endorsed_to_supplier
		plan.insert()
		plan.submit()
		return plan


@frappe.whitelist()
def get_allowed_operation_types(company: str, cheque: str) -> list[str]:
	ch = frappe.get_doc("Cheque", cheque)
	if ch.company != company:
		return []

	if ch.cheque_type == "Incoming":
		if ch.status == "In Safe":
			return ["Deposit to Bank", "Clear Direct", "Mark Returned", "Cancel", "Mark Replaced"]
		if ch.status == "Under Collection":
			return ["Clear via Bank", "Clear Direct", "Mark Returned", "Mark Replaced"]
		if ch.status == "Returned":
			return ["Collect from Customer", "Settle by Asset", "Create Installment Plan", "Mark Replaced"]
		if ch.status == "Endorsed":
			return ["Mark Endorsed Settled", "Mark Endorsed Returned"]
		if ch.status == "Endorsed Returned":
			return ["Settle Supplier After Endorsed Return", "Create Installment Plan", "Convert to Customer Debt"]
		return []

	if ch.cheque_type == "Outgoing":
		if ch.status in {"Issued", "Due"}:
			out = ["Pay Outgoing", "Outgoing Returned"]
			if ch.status == "Issued":
				out.append("Cancel")
			return out
		if ch.status == "Returned":
			return ["Settle Supplier After Return", "Create Installment Plan"]
		return []

	return []


