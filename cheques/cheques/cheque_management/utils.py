from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

import frappe
from frappe import _
from frappe.utils import flt, nowdate

from erpnext.accounts.party import get_party_account


class ChequeMgmtError(frappe.ValidationError):
	pass


@dataclass(frozen=True)
class CompanyChequeAccounts:
	incoming_safe_account: str
	under_collection_account: str
	outgoing_pdc_account: str
	default_cash_account: str
	default_bank_account: str


def get_cheque_settings(company: str) -> "frappe.model.document.Document":
	"""Fetch Cheque Settings for a company or throw."""
	if not company:
		raise ChequeMgmtError(_("Company is required."))

	name = frappe.db.exists("Cheque Settings", {"company": company})
	if not name:
		raise ChequeMgmtError(
			_("Cheque Settings is missing for Company {0}. Please create it first.").format(
				frappe.bold(company)
			)
		)
	return frappe.get_doc("Cheque Settings", name)


def get_company_cheque_accounts(company: str) -> CompanyChequeAccounts:
	cs = get_cheque_settings(company)

	required_fields = [
		"incoming_safe_account",
		"under_collection_account",
		"outgoing_pdc_account",
		"default_cash_account",
		"default_bank_account",
	]
	missing = [f for f in required_fields if not getattr(cs, f, None)]
	if missing:
		raise ChequeMgmtError(
			_("Cheque Settings is missing required accounts: {0}").format(", ".join(missing))
		)

	return CompanyChequeAccounts(
		incoming_safe_account=cs.incoming_safe_account,
		under_collection_account=cs.under_collection_account,
		outgoing_pdc_account=cs.outgoing_pdc_account,
		default_cash_account=cs.default_cash_account,
		default_bank_account=cs.default_bank_account,
	)


def ensure_account_company(account: str, company: str, label: str) -> None:
	if not account:
		raise ChequeMgmtError(_("{0} is required.").format(label))
	acc_company = frappe.db.get_value("Account", account, "company")
	if acc_company and acc_company != company:
		raise ChequeMgmtError(
			_("{0} must belong to Company {1}.").format(label, frappe.bold(company))
		)


def ensure_account_types_for_settings(company: str, accounts: CompanyChequeAccounts) -> None:
	"""Minimal but strict typing checks to prevent wrong GL buckets."""
	def _get(account: str):
		return frappe.db.get_value("Account", account, ["root_type", "account_type"], as_dict=True) or {}

	# incoming cheque buckets must be Asset
	for a, label in [
		(accounts.incoming_safe_account, _("Incoming Cheques In Safe Account")),
		(accounts.under_collection_account, _("Incoming Cheques Under Collection Account")),
	]:
		ensure_account_company(a, company, label)
		meta = _get(a)
		if meta.get("root_type") != "Asset":
			raise ChequeMgmtError(_("{0} must be an Asset account.").format(label))

	# outgoing PDC must be Liability
	ensure_account_company(accounts.outgoing_pdc_account, company, _("Outgoing Cheques Payable (PDC) Account"))
	meta = _get(accounts.outgoing_pdc_account)
	if meta.get("root_type") != "Liability":
		raise ChequeMgmtError(_("Outgoing Cheques Payable (PDC) Account must be a Liability account."))

	# cash/bank must be Cash/Bank
	ensure_account_company(accounts.default_cash_account, company, _("Default Cash Account"))
	meta = _get(accounts.default_cash_account)
	if meta.get("account_type") != "Cash":
		raise ChequeMgmtError(_("Default Cash Account must have Account Type = Cash."))

	ensure_account_company(accounts.default_bank_account, company, _("Default Bank Account"))
	meta = _get(accounts.default_bank_account)
	if meta.get("account_type") != "Bank":
		raise ChequeMgmtError(_("Default Bank Account must have Account Type = Bank."))


def get_party_ar(company: str, customer: str) -> str:
	return get_party_account("Customer", customer, company)


def get_party_ap(company: str, supplier: str) -> str:
	return get_party_account("Supplier", supplier, company)


def make_journal_entry(
	*,
	company: str,
	posting_date: str | None,
	user_remark: str,
	lines: list[dict],
) -> "frappe.model.document.Document":
	"""
	Create and submit a Journal Entry. This is the only accounting entry used.
	Each line must already include debit/credit amounts and any party fields.
	"""
	if not posting_date:
		posting_date = nowdate()

	cost_center = frappe.db.get_value("Company", company, "cost_center")
	if not cost_center:
		raise ChequeMgmtError(_("Company {0} is missing a default Cost Center.").format(company))

	je = frappe.new_doc("Journal Entry")
	je.company = company
	je.posting_date = posting_date
	je.voucher_type = "Journal Entry"
	je.user_remark = user_remark

	for row in lines:
		row = dict(row)
		row.setdefault("cost_center", cost_center)
		je.append("accounts", row)

	je.insert()
	je.submit()
	return je


def sum_amounts(rows: Iterable, field: str = "amount") -> float:
	return flt(
		sum(
			flt(getattr(r, field, 0) if hasattr(r, field) else (r.get(field) if r else 0))
			for r in rows
		)
	)


def get_notify_users(company: str) -> list[str]:
	"""Resolve notification recipients from Cheque Settings (Users or Roles)."""
	cs = get_cheque_settings(company)
	mode = (cs.notify_mode or "").strip()

	users: set[str] = set()
	if mode == "Users":
		for row in cs.get("notify_users") or []:
			if row.user:
				users.add(row.user)
	elif mode == "Roles":
		roles = [r.role for r in (cs.get("notify_roles") or []) if r.role]
		if roles:
			# Has Role: parent=user
			role_users = frappe.get_all("Has Role", filters={"role": ["in", roles]}, pluck="parent")
			if role_users:
				enabled = frappe.get_all("User", filters={"name": ["in", role_users], "enabled": 1}, pluck="name")
				users.update(enabled)

	return sorted(users)


def ensure_single_open_todo(*, user: str, reference_type: str, reference_name: str, description: str, date: str):
	"""Idempotently create an OPEN ToDo for (user, reference_type, reference_name)."""
	existing = frappe.db.exists(
		"ToDo",
		{
			"allocated_to": user,
			"reference_type": reference_type,
			"reference_name": reference_name,
			"status": ["!=", "Closed"],
		},
	)
	if existing:
		return existing

	td = frappe.get_doc(
		{
			"doctype": "ToDo",
			"allocated_to": user,
			"reference_type": reference_type,
			"reference_name": reference_name,
			"description": description,
			"date": date,
			"status": "Open",
		}
	)
	td.insert(ignore_permissions=True)
	return td.name


def close_todos(reference_type: str, reference_name: str) -> None:
	# ToDo is not submittable; mark status Closed.
	frappe.db.sql(
		"""
		update `tabToDo`
		set status='Closed'
		where reference_type=%s and reference_name=%s and status!='Closed'
		""",
		(reference_type, reference_name),
	)


