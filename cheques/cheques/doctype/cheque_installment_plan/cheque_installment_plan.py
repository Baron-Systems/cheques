from __future__ import annotations

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import add_days, add_months, flt, nowdate

from cheques.cheques.cheque_management.utils import (
	ChequeMgmtError,
	get_company_cheque_accounts,
	get_party_ap,
	get_party_ar,
	make_journal_entry,
)


class ChequeInstallmentPlan(Document):
	def validate(self):
		get_company_cheque_accounts(self.company)
		if self.plan_for == "Customer":
			if not self.party_customer:
				raise ChequeMgmtError(_("Customer is required for Customer installment plan."))
			self.party_supplier = None
		elif self.plan_for == "Supplier":
			if not self.party_supplier:
				raise ChequeMgmtError(_("Supplier is required for Supplier installment plan."))
			self.party_customer = None
		else:
			raise ChequeMgmtError(_("Plan For is required."))

		self.total_amount = flt(self.total_amount)
		self.remaining_amount = flt(self.remaining_amount)
		if self.remaining_amount < 0:
			raise ChequeMgmtError(_("Remaining Amount cannot be negative."))

	def generate_schedule(self):
		"""Auto-generate schedule rows based on frequency and installment count."""
		if self.docstatus != 1:
			raise ChequeMgmtError(_("Installment Plan must be submitted before generating schedule."))
		if self.plan_type != "Auto":
			raise ChequeMgmtError(_("Plan Type must be Auto to generate schedule."))
		if not self.installment_count or self.installment_count <= 0:
			raise ChequeMgmtError(_("Installment Count must be greater than zero."))
		if not self.frequency_unit or not self.frequency_value:
			raise ChequeMgmtError(_("Frequency is required."))

		start = self.start_date or nowdate()
		per = flt(self.total_amount) / flt(self.installment_count)
		self.set("schedule", [])

		for i in range(int(self.installment_count)):
			if self.frequency_unit == "Days":
				due = add_days(start, i * int(self.frequency_value))
			elif self.frequency_unit == "Weeks":
				due = add_days(start, i * int(self.frequency_value) * 7)
			else:
				due = add_months(start, i * int(self.frequency_value))

			self.append("schedule", {"due_date": due, "amount": per, "paid_amount": 0, "status": "Unpaid"})

		self.save()

	@frappe.whitelist()
	def record_installment_payment(
		self, amount: float, mode: str = "Cash", account: str | None = None, posting_date: str | None = None
	):
		"""Record a payment against remaining amount. Creates JE only (no Payment Entry)."""
		if self.docstatus != 1:
			raise ChequeMgmtError(_("Installment Plan must be submitted."))
		if self.plan_status != "Active":
			raise ChequeMgmtError(_("Installment Plan is not Active."))

		amount = flt(amount)
		if amount <= 0:
			raise ChequeMgmtError(_("Amount must be greater than zero."))
		if amount > flt(self.remaining_amount):
			raise ChequeMgmtError(_("Amount cannot exceed remaining amount."))

		accounts = get_company_cheque_accounts(self.company)
		if not account:
			account = accounts.default_cash_account if mode == "Cash" else accounts.default_bank_account

		cheque = frappe.get_doc("Cheque", self.related_cheque)

		if self.plan_for == "Customer":
			ar = get_party_ar(self.company, self.party_customer)
			je = make_journal_entry(
				company=self.company,
				posting_date=posting_date,
				user_remark=f"Installment Payment for Plan {self.name} (Customer)",
				lines=[
					{"account": account, "debit_in_account_currency": amount},
					{
						"account": ar,
						"party_type": "Customer",
						"party": self.party_customer,
						"credit_in_account_currency": amount,
					},
				],
			)
			cheque.flags.updated_by_system = True
			cheque.collected_amount = flt(cheque.collected_amount) + amount

		else:
			ap = get_party_ap(self.company, self.party_supplier)
			je = make_journal_entry(
				company=self.company,
				posting_date=posting_date,
				user_remark=f"Installment Payment for Plan {self.name} (Supplier)",
				lines=[
					{
						"account": ap,
						"party_type": "Supplier",
						"party": self.party_supplier,
						"debit_in_account_currency": amount,
					},
					{"account": account, "credit_in_account_currency": amount},
				],
			)
			cheque.flags.updated_by_system = True
			cheque.endorsement_supplier_paid_amount = flt(getattr(cheque, "endorsement_supplier_paid_amount", 0)) + amount

		cheque.last_journal_entry = je.name
		cheque.add_action_log("Installment Payment", journal_entry=je.name, notes=f"Plan {self.name}")
		cheque.save(ignore_permissions=True)

		self.remaining_amount = flt(self.remaining_amount) - amount

		remaining_to_apply = amount
		for row in self.get("schedule") or []:
			if remaining_to_apply <= 0:
				break
			row_amount = flt(row.amount)
			row_paid = flt(row.paid_amount)
			if row_paid >= row_amount:
				row.status = "Paid"
				continue
			can_apply = min(row_amount - row_paid, remaining_to_apply)
			row.paid_amount = row_paid + can_apply
			remaining_to_apply -= can_apply
			row.status = "Paid" if flt(row.paid_amount) >= row_amount else "Partly"

		if flt(self.remaining_amount) <= 0:
			self.plan_status = "Completed"
			if cheque.cheque_type == "Incoming" and cheque.status == "Installment Active":
				cheque.flags.updated_by_system = True
				cheque.status = "Cleared"
				cheque.cleared_on = posting_date or nowdate()
				cheque.save(ignore_permissions=True)
			elif cheque.cheque_type == "Outgoing" and cheque.status == "Installment Active":
				cheque.flags.updated_by_system = True
				cheque.status = "Paid"
				cheque.cleared_on = posting_date or nowdate()
				cheque.save(ignore_permissions=True)

		self.save()
		return {"journal_entry": je.name, "remaining_amount": self.remaining_amount, "plan_status": self.plan_status}


