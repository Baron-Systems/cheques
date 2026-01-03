from __future__ import annotations

import frappe
from frappe import _
from frappe.utils import nowdate

from cheques.cheques.cheque_management.utils import (
	close_todos,
	ensure_single_open_todo,
	get_notify_users,
)


INCOMING_DUE_STATUSES = {"In Safe", "Under Collection"}
OUTGOING_DUE_STATUSES = {"Issued", "Due"}
ENDORSED_DUE_STATUSES = {"Endorsed"}

INCOMING_RESOLVED = {"Cleared", "Returned", "Installment Active", "Replaced", "Settled by Asset", "Cancelled"}
OUTGOING_RESOLVED = {"Paid", "Returned", "Installment Active", "Replaced", "Cancelled"}
ENDORSED_RESOLVED = {"Endorsed Returned", "Endorsed Settled", "Cancelled"}


def create_due_cheque_todos():
	"""Daily job: create persistent ToDo reminders for cheques due/overdue. No accounting entries."""
	today = nowdate()

	# Find companies with cheque settings first to avoid scanning all
	companies = frappe.get_all("Cheque Settings", pluck="company")
	for company in companies:
		users = get_notify_users(company)
		if not users:
			continue

		cheques = frappe.get_all(
			"Cheque",
			filters={
				"company": company,
				"due_date": ["<=", today],
				"status": ["in", list(INCOMING_DUE_STATUSES | OUTGOING_DUE_STATUSES | ENDORSED_DUE_STATUSES)],
			},
			fields=["name", "cheque_no", "cheque_type", "status", "amount", "due_date"],
		)
		for ch in cheques:
			desc = _("Cheque {0} ({1}) is due/overdue (Status: {2}, Amount: {3}, Due: {4}).").format(
				frappe.bold(ch.cheque_no),
				ch.cheque_type,
				ch.status,
				ch.amount,
				ch.due_date,
			)
			for u in users:
				ensure_single_open_todo(
					user=u,
					reference_type="Cheque",
					reference_name=ch.name,
					description=desc,
					date=today,
				)


def close_due_cheque_todos_for_resolved_cheques():
	"""Daily job: close ToDos for cheques that reached resolved status."""
	resolved_statuses = list(INCOMING_RESOLVED | OUTGOING_RESOLVED | ENDORSED_RESOLVED)
	resolved = frappe.get_all("Cheque", filters={"status": ["in", resolved_statuses]}, pluck="name")
	for name in resolved:
		close_todos("Cheque", name)


def create_installment_todos():
	"""Daily job: create ToDos for installments due today until paid."""
	today = nowdate()
	companies = frappe.get_all("Cheque Settings", pluck="company")
	for company in companies:
		users = get_notify_users(company)
		if not users:
			continue

		plans = frappe.get_all(
			"Cheque Installment Plan",
			filters={"company": company, "plan_status": "Active", "docstatus": 1},
			pluck="name",
		)
		for plan_name in plans:
			plan = frappe.get_doc("Cheque Installment Plan", plan_name)
			for row in plan.get("schedule") or []:
				if row.due_date == today and row.status != "Paid":
					desc = _("Installment due today for Plan {0}: {1} (Due: {2}).").format(
						frappe.bold(plan.name), row.amount, row.due_date
					)
					for u in users:
						ensure_single_open_todo(
							user=u,
							reference_type="Cheque Installment Plan",
							reference_name=plan.name,
							description=desc,
							date=today,
						)


def daily_cheque_scheduler():
	"""Entry point for hooks daily_maintenance."""
	create_due_cheque_todos()
	create_installment_todos()
	close_due_cheque_todos_for_resolved_cheques()


