from __future__ import annotations

import frappe
from frappe import _


def execute(filters=None):
	filters = frappe._dict(filters or {})
	if not filters.get("company"):
		return get_columns(), []

	columns = get_columns()
	data = get_data(filters)
	return columns, data


def get_columns():
	return [
		{"fieldname": "cheque_no", "label": _("Cheque No"), "fieldtype": "Data", "width": 140},
		{"fieldname": "cheque_type", "label": _("Cheque Type"), "fieldtype": "Data", "width": 90},
		{"fieldname": "cheque_origin", "label": _("Cheque Origin"), "fieldtype": "Data", "width": 90},
		{"fieldname": "status", "label": _("Status"), "fieldtype": "Data", "width": 130},
		{"fieldname": "customer", "label": _("Customer"), "fieldtype": "Link", "options": "Customer", "width": 160},
		{"fieldname": "supplier", "label": _("Supplier"), "fieldtype": "Link", "options": "Supplier", "width": 160},
		{
			"fieldname": "endorsed_to_supplier",
			"label": _("Endorsed To Supplier"),
			"fieldtype": "Link",
			"options": "Supplier",
			"width": 160,
		},
		{"fieldname": "amount", "label": _("Amount"), "fieldtype": "Currency", "width": 120},
		{"fieldname": "due_date", "label": _("Due Date"), "fieldtype": "Date", "width": 100},
		{"fieldname": "posting_date", "label": _("Posting Date"), "fieldtype": "Date", "width": 100},
		{"fieldname": "deposited_on", "label": _("Deposited On"), "fieldtype": "Date", "width": 100},
		{"fieldname": "cleared_on", "label": _("Cleared On"), "fieldtype": "Date", "width": 100},
		{"fieldname": "returned_on", "label": _("Returned On"), "fieldtype": "Date", "width": 100},
		{"fieldname": "bank_account", "label": _("Bank Account"), "fieldtype": "Link", "options": "Account", "width": 160},
		{"fieldname": "source_entry", "label": _("Source Entry"), "fieldtype": "Link", "options": "Cheque Entry", "width": 140},
		{
			"fieldname": "last_operation",
			"label": _("Last Operation"),
			"fieldtype": "Link",
			"options": "Cheque Operations",
			"width": 140,
		},
		{
			"fieldname": "last_journal_entry",
			"label": _("Last Journal Entry"),
			"fieldtype": "Link",
			"options": "Journal Entry",
			"width": 140,
		},
		{"fieldname": "cheque_image", "label": _("Image"), "fieldtype": "Data", "width": 120},
	]


def get_data(filters):
	conds = ["company=%(company)s"]
	values = {"company": filters.company}

	if filters.get("cheque_no"):
		conds.append("cheque_no=%(cheque_no)s")
		values["cheque_no"] = filters.cheque_no
	if filters.get("cheque_type"):
		conds.append("cheque_type=%(cheque_type)s")
		values["cheque_type"] = filters.cheque_type
	if filters.get("status"):
		conds.append("status=%(status)s")
		values["status"] = filters.status
	if filters.get("customer"):
		conds.append("customer=%(customer)s")
		values["customer"] = filters.customer
	if filters.get("supplier"):
		conds.append("supplier=%(supplier)s")
		values["supplier"] = filters.supplier
	if filters.get("endorsed_to_supplier"):
		conds.append("endorsed_to_supplier=%(endorsed_to_supplier)s")
		values["endorsed_to_supplier"] = filters.endorsed_to_supplier
	if filters.get("bank_account"):
		conds.append("bank_account=%(bank_account)s")
		values["bank_account"] = filters.bank_account
	if filters.get("from_due_date") and filters.get("to_due_date"):
		conds.append("due_date between %(from_due_date)s and %(to_due_date)s")
		values["from_due_date"] = filters.from_due_date
		values["to_due_date"] = filters.to_due_date
	if filters.get("from_posting_date") and filters.get("to_posting_date"):
		conds.append("posting_date between %(from_posting_date)s and %(to_posting_date)s")
		values["from_posting_date"] = filters.from_posting_date
		values["to_posting_date"] = filters.to_posting_date
	if filters.get("min_amount") is not None:
		conds.append("amount >= %(min_amount)s")
		values["min_amount"] = filters.min_amount
	if filters.get("max_amount") is not None:
		conds.append("amount <= %(max_amount)s")
		values["max_amount"] = filters.max_amount
	if filters.get("has_image") in (0, 1, "0", "1"):
		if int(filters.has_image) == 1:
			conds.append("ifnull(cheque_image,'') != ''")
		else:
			conds.append("ifnull(cheque_image,'') = ''")

	where = " and ".join(conds)
	return frappe.db.sql(
		f"""
		select
			cheque_no, cheque_type, cheque_origin, status,
			customer, supplier, endorsed_to_supplier,
			amount, due_date, posting_date, deposited_on, cleared_on, returned_on,
			bank_account, source_entry, last_operation, last_journal_entry, cheque_image
		from `tabCheque`
		where {where}
		order by posting_date desc, due_date desc, cheque_no asc
		""",
		values,
		as_dict=True,
	)


