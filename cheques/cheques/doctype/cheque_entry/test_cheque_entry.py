from __future__ import annotations

import frappe
from frappe.tests.utils import FrappeTestCase
from frappe.utils import nowdate

from erpnext.accounts.test.accounts_mixin import AccountsTestMixin
from erpnext.accounts.doctype.sales_invoice.test_sales_invoice import create_sales_invoice


class TestChequeEntry(AccountsTestMixin, FrappeTestCase):
	def setUp(self):
		self.create_company(company_name="_Test Cheque Company", abbr="_CHQ")
		self.create_customer(customer_name="_Test Cheque Customer")
		self.create_supplier(supplier_name="_Test Cheque Supplier")
		self.clear_old_entries()
		self._setup_cheque_accounts_and_settings()

	def tearDown(self):
		frappe.db.rollback()

	def _setup_cheque_accounts_and_settings(self):
		# Create required cheque accounts under standard groups
		self.incoming_safe = self._ensure_account("Incoming Cheques In Safe", "Current Assets - _CHQ")
		self.under_collection = self._ensure_account("Incoming Cheques Under Collection", "Current Assets - _CHQ")
		self.outgoing_pdc = self._ensure_account("Outgoing Cheques Payable (PDC)", "Current Liabilities - _CHQ")

		cs = frappe.new_doc("Cheque Settings")
		cs.company = self.company
		cs.incoming_safe_account = self.incoming_safe
		cs.under_collection_account = self.under_collection
		cs.outgoing_pdc_account = self.outgoing_pdc
		cs.default_cash_account = self.cash  # Cash - _CHQ (Account Type Cash)
		cs.default_bank_account = self.bank  # HDFC - _CHQ (Account Type Bank)
		cs.allow_duplicate_cheque_no = 0
		cs.cheque_image_required = 0
		cs.notify_mode = "Users"
		cs.append("notify_users", {"user": "Administrator"})
		cs.insert(ignore_permissions=True)

	def _ensure_account(self, account_name: str, parent: str) -> str:
		name = f"{account_name} - _CHQ"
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

	def test_ui_receive_without_customer_fail(self):
		doc = frappe.new_doc("Cheque Entry")
		doc.company = self.company
		doc.posting_date = nowdate()
		doc.entry_type = "Receive Incoming Cheque"
		doc.append("cheque_lines", {"cheque_no": "RCV-001", "due_date": nowdate(), "amount": 100})
		with self.assertRaises(frappe.ValidationError):
			doc.insert()

	def test_ui_receive_with_supplier_fail(self):
		doc = frappe.new_doc("Cheque Entry")
		doc.company = self.company
		doc.posting_date = nowdate()
		doc.entry_type = "Receive Incoming Cheque"
		doc.customer = self.customer
		doc.supplier = self.supplier
		doc.append("cheque_lines", {"cheque_no": "RCV-002", "due_date": nowdate(), "amount": 100})
		with self.assertRaises(frappe.ValidationError):
			doc.insert()

	def test_ui_issue_without_supplier_fail(self):
		doc = frappe.new_doc("Cheque Entry")
		doc.company = self.company
		doc.posting_date = nowdate()
		doc.entry_type = "Issue Outgoing Cheque"
		doc.append("issue_cheque_lines", {"cheque_no": "ISS-001", "due_date": nowdate(), "amount": 100})
		with self.assertRaises(frappe.ValidationError):
			doc.insert()

	def test_ui_endorse_without_supplier_fail(self):
		doc = frappe.new_doc("Cheque Entry")
		doc.company = self.company
		doc.posting_date = nowdate()
		doc.entry_type = "Endorse Existing Incoming Cheques"
		with self.assertRaises(frappe.ValidationError):
			doc.insert()

	def test_ui_endorse_cheque_not_in_safe_fail(self):
		si = create_sales_invoice(
			company=self.company,
			customer=self.customer,
			debit_to=self.debit_to,
			qty=1,
			rate=100,
		)
		# create incoming cheque (receive)
		recv = frappe.get_doc(
			{
				"doctype": "Cheque Entry",
				"company": self.company,
				"posting_date": nowdate(),
				"entry_type": "Receive Incoming Cheque",
				"customer": self.customer,
				"sales_invoice": si.name,
				"cheque_lines": [{"cheque_no": "RCV-003", "due_date": nowdate(), "amount": 100}],
			}
		)
		recv.insert().submit()
		chq = frappe.get_all("Cheque", filters={"company": self.company, "cheque_no": "RCV-003"}, pluck="name")[0]

		# move out of safe (deposit)
		op = frappe.get_doc(
			{
				"doctype": "Cheque Operations",
				"company": self.company,
				"posting_date": nowdate(),
				"cheque": chq,
				"operation_type": "Deposit to Bank",
			}
		)
		op.insert().submit()

		# now try endorse -> should fail
		end = frappe.new_doc("Cheque Entry")
		end.company = self.company
		end.posting_date = nowdate()
		end.entry_type = "Endorse Existing Incoming Cheques"
		end.endorse_supplier = self.supplier
		end.append("endorse_pick_list", {"cheque": chq})
		with self.assertRaises(frappe.ValidationError):
			end.insert()

	def test_gl_receive_incoming(self):
		si = create_sales_invoice(
			company=self.company,
			customer=self.customer,
			debit_to=self.debit_to,
			qty=1,
			rate=250,
		)
		doc = frappe.get_doc(
			{
				"doctype": "Cheque Entry",
				"company": self.company,
				"posting_date": nowdate(),
				"entry_type": "Receive Incoming Cheque",
				"customer": self.customer,
				"sales_invoice": si.name,
				"cheque_lines": [{"cheque_no": "RCV-GL-001", "due_date": nowdate(), "amount": 250}],
			}
		)
		doc.insert().submit()

		# Should settle the invoice immediately via JE reference linkage
		outstanding = frappe.db.get_value("Sales Invoice", si.name, "outstanding_amount")
		self.assertEqual(float(outstanding), 0.0)

		chq = frappe.get_all(
			"Cheque",
			filters={"company": self.company, "cheque_no": "RCV-GL-001"},
			fields=["name", "last_journal_entry"],
		)[0]
		gle = self._gl(chq.last_journal_entry)
		self._assert_gl_has(gle, account=self.incoming_safe, debit=250, credit=0)
		self._assert_gl_has(
			gle, account=self.debit_to, debit=0, credit=250, party_type="Customer", party=self.customer
		)

	def test_gl_issue_outgoing(self):
		doc = frappe.get_doc(
			{
				"doctype": "Cheque Entry",
				"company": self.company,
				"posting_date": nowdate(),
				"entry_type": "Issue Outgoing Cheque",
				"supplier": self.supplier,
				"issue_cheque_lines": [{"cheque_no": "ISS-GL-001", "due_date": nowdate(), "amount": 300}],
			}
		)
		doc.insert().submit()

		chq = frappe.get_all(
			"Cheque", filters={"company": self.company, "cheque_no": "ISS-GL-001"}, fields=["last_journal_entry"]
		)[0]
		gle = self._gl(chq.last_journal_entry)
		self._assert_gl_has(
			gle, account=self.creditors, debit=300, credit=0, party_type="Supplier", party=self.supplier
		)
		self._assert_gl_has(gle, account=self.outgoing_pdc, debit=0, credit=300)

	def test_gl_endorsement_j1(self):
		si = create_sales_invoice(
			company=self.company,
			customer=self.customer,
			debit_to=self.debit_to,
			qty=1,
			rate=400,
		)
		# Receive first
		recv = frappe.get_doc(
			{
				"doctype": "Cheque Entry",
				"company": self.company,
				"posting_date": nowdate(),
				"entry_type": "Receive Incoming Cheque",
				"customer": self.customer,
				"sales_invoice": si.name,
				"cheque_lines": [{"cheque_no": "END-001", "due_date": nowdate(), "amount": 400}],
			}
		)
		recv.insert().submit()
		chq = frappe.get_all("Cheque", filters={"company": self.company, "cheque_no": "END-001"}, fields=["name"])[0]

		end = frappe.get_doc(
			{
				"doctype": "Cheque Entry",
				"company": self.company,
				"posting_date": nowdate(),
				"entry_type": "Endorse Existing Incoming Cheques",
				"endorse_supplier": self.supplier,
				"endorse_pick_list": [{"cheque": chq.name}],
			}
		)
		end.insert().submit()

		chq2 = frappe.get_doc("Cheque", chq.name)
		gle = self._gl(chq2.last_journal_entry)
		self._assert_gl_has(
			gle, account=self.creditors, debit=400, credit=0, party_type="Supplier", party=self.supplier
		)
		self._assert_gl_has(gle, account=self.incoming_safe, debit=0, credit=400)


