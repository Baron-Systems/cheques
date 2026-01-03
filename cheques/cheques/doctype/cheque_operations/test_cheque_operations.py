from __future__ import annotations

import frappe
from frappe.tests.utils import FrappeTestCase
from frappe.utils import nowdate

from erpnext.accounts.test.accounts_mixin import AccountsTestMixin
from erpnext.accounts.doctype.sales_invoice.test_sales_invoice import create_sales_invoice
from cheques.cheques.cheque_management.scheduler import daily_cheque_scheduler


class TestChequeOperations(AccountsTestMixin, FrappeTestCase):
	def setUp(self):
		self.create_company(company_name="_Test Cheque Ops Company", abbr="_CHO")
		self.create_customer(customer_name="_Test Ops Customer")
		self.create_supplier(supplier_name="_Test Ops Supplier")
		self.clear_old_entries()
		self._setup_cheque_accounts_and_settings()

	def tearDown(self):
		frappe.db.rollback()

	def _setup_cheque_accounts_and_settings(self):
		self.incoming_safe = self._ensure_account("Incoming Cheques In Safe", "Current Assets - _CHO")
		self.under_collection = self._ensure_account("Incoming Cheques Under Collection", "Current Assets - _CHO")
		self.outgoing_pdc = self._ensure_account("Outgoing Cheques Payable (PDC)", "Current Liabilities - _CHO")

		cs = frappe.new_doc("Cheque Settings")
		cs.company = self.company
		cs.incoming_safe_account = self.incoming_safe
		cs.under_collection_account = self.under_collection
		cs.outgoing_pdc_account = self.outgoing_pdc
		cs.default_cash_account = self.cash
		cs.default_bank_account = self.bank
		cs.allow_duplicate_cheque_no = 1
		cs.cheque_image_required = 0
		cs.notify_mode = "Users"
		cs.append("notify_users", {"user": "Administrator"})
		cs.insert(ignore_permissions=True)

	def _ensure_account(self, account_name: str, parent: str) -> str:
		name = f"{account_name} - _CHO"
		if frappe.db.exists("Account", name):
			return name
		acc = frappe.new_doc("Account")
		acc.account_name = account_name
		acc.parent_account = parent
		acc.company = self.company
		acc.insert()
		return acc.name

	def _gl(self, je_name: str):
		return frappe.get_all(
			"GL Entry",
			filters={
				"voucher_type": "Journal Entry",
				"voucher_no": je_name,
				"company": self.company,
				"is_cancelled": 0,
			},
			fields=["account", "debit", "credit", "party_type", "party"],
			order_by="account asc, debit desc, credit desc",
		)

	def _assert_gl_has(self, gle_rows, *, account, debit=0, credit=0, party_type=None, party=None):
		for r in gle_rows:
			if (
				r.account == account
				and float(r.debit) == float(debit)
				and float(r.credit) == float(credit)
				and (party_type is None or r.party_type == party_type)
				and (party is None or r.party == party)
			):
				return
		raise AssertionError(
			f"Missing GL row: {account} Dr {debit} Cr {credit} Party {party_type}:{party}. Got={gle_rows}"
		)

	def _receive_one(self, cheque_no: str, amount: float):
		si = create_sales_invoice(
			company=self.company,
			customer=self.customer,
			debit_to=self.debit_to,
			qty=1,
			rate=amount,
		)
		doc = frappe.get_doc(
			{
				"doctype": "Cheque Entry",
				"company": self.company,
				"posting_date": nowdate(),
				"entry_type": "Receive Incoming Cheque",
				"customer": self.customer,
				"sales_invoice": si.name,
				"cheque_lines": [{"cheque_no": cheque_no, "due_date": nowdate(), "amount": amount}],
			}
		)
		doc.insert().submit()
		return frappe.get_all(
			"Cheque", filters={"company": self.company, "cheque_no": cheque_no}, fields=["name", "last_journal_entry"]
		)[0]

	def _issue_one(self, cheque_no: str, amount: float):
		doc = frappe.get_doc(
			{
				"doctype": "Cheque Entry",
				"company": self.company,
				"posting_date": nowdate(),
				"entry_type": "Issue Outgoing Cheque",
				"supplier": self.supplier,
				"issue_cheque_lines": [{"cheque_no": cheque_no, "due_date": nowdate(), "amount": amount}],
			}
		)
		doc.insert().submit()
		return frappe.get_all(
			"Cheque", filters={"company": self.company, "cheque_no": cheque_no}, fields=["name", "last_journal_entry"]
		)[0]

	def test_gl_deposit_and_clear_bank(self):
		chq = self._receive_one("DEP-001", 500)

		op1 = frappe.get_doc(
			{
				"doctype": "Cheque Operations",
				"company": self.company,
				"posting_date": nowdate(),
				"cheque": chq.name,
				"operation_type": "Deposit to Bank",
			}
		)
		op1.insert().submit()
		ch = frappe.get_doc("Cheque", chq.name)
		gle = self._gl(ch.last_journal_entry)
		self._assert_gl_has(gle, account=self.under_collection, debit=500, credit=0)
		self._assert_gl_has(gle, account=self.incoming_safe, debit=0, credit=500)

		op2 = frappe.get_doc(
			{
				"doctype": "Cheque Operations",
				"company": self.company,
				"posting_date": nowdate(),
				"cheque": chq.name,
				"operation_type": "Clear via Bank",
				"bank_account": self.bank,
			}
		)
		op2.insert().submit()
		ch = frappe.get_doc("Cheque", chq.name)
		gle = self._gl(ch.last_journal_entry)
		self._assert_gl_has(gle, account=self.bank, debit=500, credit=0)
		self._assert_gl_has(gle, account=self.under_collection, debit=0, credit=500)

	def test_gl_return_from_under_collection(self):
		chq = self._receive_one("RET-001", 600)
		frappe.get_doc(
			{
				"doctype": "Cheque Operations",
				"company": self.company,
				"posting_date": nowdate(),
				"cheque": chq.name,
				"operation_type": "Deposit to Bank",
			}
		).insert().submit()

		op = frappe.get_doc(
			{
				"doctype": "Cheque Operations",
				"company": self.company,
				"posting_date": nowdate(),
				"cheque": chq.name,
				"operation_type": "Mark Returned",
			}
		)
		op.insert().submit()
		ch = frappe.get_doc("Cheque", chq.name)
		gle = self._gl(ch.last_journal_entry)
		self._assert_gl_has(gle, account=self.debit_to, debit=600, credit=0, party_type="Customer", party=self.customer)
		self._assert_gl_has(gle, account=self.under_collection, debit=0, credit=600)

	def test_gl_outgoing_pay_and_return(self):
		chq = self._issue_one("OUT-001", 700)

		op = frappe.get_doc(
			{
				"doctype": "Cheque Operations",
				"company": self.company,
				"posting_date": nowdate(),
				"cheque": chq.name,
				"operation_type": "Pay Outgoing",
				"clear_to": "Cash",
				"cash_account": self.cash,
			}
		)
		op.insert().submit()
		ch = frappe.get_doc("Cheque", chq.name)
		gle = self._gl(ch.last_journal_entry)
		self._assert_gl_has(gle, account=self.outgoing_pdc, debit=700, credit=0)
		self._assert_gl_has(gle, account=self.cash, debit=0, credit=700)

		chq2 = self._issue_one("OUT-002", 800)
		op2 = frappe.get_doc(
			{
				"doctype": "Cheque Operations",
				"company": self.company,
				"posting_date": nowdate(),
				"cheque": chq2.name,
				"operation_type": "Outgoing Returned",
			}
		)
		op2.insert().submit()
		ch2 = frappe.get_doc("Cheque", chq2.name)
		gle2 = self._gl(ch2.last_journal_entry)
		self._assert_gl_has(gle2, account=self.outgoing_pdc, debit=800, credit=0)
		self._assert_gl_has(
			gle2, account=self.creditors, debit=0, credit=800, party_type="Supplier", party=self.supplier
		)

	def test_gl_partial_collection_after_return(self):
		chq = self._receive_one("PAR-001", 900)
		frappe.get_doc(
			{
				"doctype": "Cheque Operations",
				"company": self.company,
				"posting_date": nowdate(),
				"cheque": chq.name,
				"operation_type": "Mark Returned",
			}
		).insert().submit()

		op = frappe.get_doc(
			{
				"doctype": "Cheque Operations",
				"company": self.company,
				"posting_date": nowdate(),
				"cheque": chq.name,
				"operation_type": "Collect from Customer",
				"clear_to": "Cash",
				"cash_account": self.cash,
				"operation_amount": 300,
			}
		)
		op.insert().submit()
		ch = frappe.get_doc("Cheque", chq.name)
		self.assertEqual(float(ch.collected_amount), 300.0)
		self.assertEqual(float(ch.remaining_amount), 600.0)
		gle = self._gl(ch.last_journal_entry)
		self._assert_gl_has(gle, account=self.cash, debit=300, credit=0)
		self._assert_gl_has(gle, account=self.debit_to, debit=0, credit=300, party_type="Customer", party=self.customer)

	def test_gl_endorsed_return_supplier_settle_and_customer_claim(self):
		recv = self._receive_one("E2E-001", 1000)
		end = frappe.get_doc(
			{
				"doctype": "Cheque Entry",
				"company": self.company,
				"posting_date": nowdate(),
				"entry_type": "Endorse Existing Incoming Cheques",
				"endorse_supplier": self.supplier,
				"endorse_pick_list": [{"cheque": recv.name}],
			}
		)
		end.insert().submit()

		ch = frappe.get_doc("Cheque", recv.name)
		self.assertEqual(ch.status, "Endorsed")

		op1 = frappe.get_doc(
			{
				"doctype": "Cheque Operations",
				"company": self.company,
				"posting_date": nowdate(),
				"cheque": recv.name,
				"operation_type": "Mark Endorsed Returned",
			}
		)
		op1.insert().submit()
		ch = frappe.get_doc("Cheque", recv.name)
		gle1 = self._gl(ch.last_journal_entry)
		self._assert_gl_has(gle1, account=self.incoming_safe, debit=1000, credit=0)
		self._assert_gl_has(
			gle1, account=self.creditors, debit=0, credit=1000, party_type="Supplier", party=self.supplier
		)

		op2 = frappe.get_doc(
			{
				"doctype": "Cheque Operations",
				"company": self.company,
				"posting_date": nowdate(),
				"cheque": recv.name,
				"operation_type": "Settle Supplier After Endorsed Return",
				"clear_to": "Cash",
				"cash_account": self.cash,
				"operation_amount": 1000,
			}
		)
		op2.insert().submit()
		ch = frappe.get_doc("Cheque", recv.name)
		gle2 = self._gl(ch.last_journal_entry)
		self._assert_gl_has(
			gle2, account=self.creditors, debit=1000, credit=0, party_type="Supplier", party=self.supplier
		)
		self._assert_gl_has(gle2, account=self.cash, debit=0, credit=1000)

		op3 = frappe.get_doc(
			{
				"doctype": "Cheque Operations",
				"company": self.company,
				"posting_date": nowdate(),
				"cheque": recv.name,
				"operation_type": "Convert to Customer Debt",
			}
		)
		op3.insert().submit()
		ch = frappe.get_doc("Cheque", recv.name)
		gle3 = self._gl(ch.last_journal_entry)
		self._assert_gl_has(gle3, account=self.debit_to, debit=1000, credit=0, party_type="Customer", party=self.customer)
		self._assert_gl_has(gle3, account=self.incoming_safe, debit=0, credit=1000)

	def test_notification_persistence_todo(self):
		chq = self._receive_one("TODO-001", 111)
		ch = frappe.get_doc("Cheque", chq.name)
		ch.flags.updated_by_system = True
		ch.due_date = nowdate()
		ch.save(ignore_permissions=True)

		daily_cheque_scheduler()
		todos = frappe.get_all(
			"ToDo",
			filters={"reference_type": "Cheque", "reference_name": ch.name, "status": ["!=", "Closed"]},
			pluck="name",
		)
		self.assertTrue(todos)

		op = frappe.get_doc(
			{
				"doctype": "Cheque Operations",
				"company": self.company,
				"posting_date": nowdate(),
				"cheque": ch.name,
				"operation_type": "Clear Direct",
				"clear_to": "Cash",
				"cash_account": self.cash,
			}
		)
		op.insert().submit()

		open_todos = frappe.get_all(
			"ToDo",
			filters={"reference_type": "Cheque", "reference_name": ch.name, "status": ["!=", "Closed"]},
			pluck="name",
		)
		self.assertFalse(open_todos)


