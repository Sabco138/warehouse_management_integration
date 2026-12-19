# Copyright (c) 2026, Angel and contributors
# For license information, please see license.txt

import json
import frappe
from frappe import _
from frappe.utils import flt, cint


def build_sc_lookup_queues(sc_items_list):
	"""Indexes Stock Confirmation Item rows by purchase_receipt_item with an item_code fallback queue."""
	by_pr_item = {}
	fallback_by_item = {}
	for row in sc_items_list or []:
		pr_item_key = row.get("purchase_receipt_item")
		if pr_item_key:
			by_pr_item.setdefault(pr_item_key, []).append(row)
		elif row.get("item_code"):
			fallback_by_item.setdefault(row.item_code, []).append(row)
	return by_pr_item, fallback_by_item


def _pick_best_candidate_idx(candidates, pr_item):
	target_wh = pr_item.get("warehouse")
	target_qty = flt(pr_item.get("qty"))
	for idx, cand in enumerate(candidates):
		cand_wh = cand.get("accepted_warehouse") or cand.get("target_warehouse")
		cand_qty = flt(cand.get("received_qty"))
		if target_wh and cand_wh == target_wh and cand_qty == target_qty:
			return idx
	for idx, cand in enumerate(candidates):
		cand_wh = cand.get("accepted_warehouse") or cand.get("target_warehouse")
		if target_wh and cand_wh == target_wh:
			return idx
	return 0


def pop_matching_sc_row(pr_item, by_pr_item, fallback_by_item):
	"""Matches one Purchase Receipt Item 1-to-1 with a Stock Confirmation row without overwriting splits."""
	pr_item_name = pr_item.get("name")
	item_code = pr_item.get("item_code")

	if pr_item_name and by_pr_item.get(pr_item_name):
		candidates = by_pr_item[pr_item_name]
		best_idx = _pick_best_candidate_idx(candidates, pr_item)
		matched = candidates.pop(best_idx)
		# Move any remaining legacy unlinked duplicates to fallback queue for split PR rows
		if candidates and item_code:
			fallback_by_item.setdefault(item_code, []).extend(candidates)
			by_pr_item[pr_item_name] = []
		return matched

	if item_code and fallback_by_item.get(item_code):
		candidates = fallback_by_item[item_code]
		best_idx = _pick_best_candidate_idx(candidates, pr_item)
		return candidates.pop(best_idx)

	return None


def _sync_recheck_rows_on_doc(pr):
	"""Synchronizes custom_recheck_items 1-to-1 with Purchase Receipt items in memory."""
	if not pr.get("items"):
		return

	# Fetch linked Stock Confirmation details if any (prefer Draft SC, else latest Submitted SC)
	sc_by_pr_item, sc_fallback_by_item = {}, {}
	sc_name = frappe.db.get_value(
		"Stock Confirmation",
		{"purchase_receipt": pr.name, "docstatus": 0},
		"name",
		order_by="creation desc",
	) or frappe.db.get_value(
		"Stock Confirmation",
		{"purchase_receipt": pr.name, "docstatus": 1},
		"name",
		order_by="creation desc",
	)
	if sc_name:
		sc_doc = frappe.get_doc("Stock Confirmation", sc_name)
		sc_by_pr_item, sc_fallback_by_item = build_sc_lookup_queues(sc_doc.items)

	# Index existing recheck rows strictly by purchase_receipt_item first, then fallback by item_code
	pr_item_names = {itm.name for itm in pr.items if itm.name}
	existing_by_pr_item = {}
	existing_fallback = {}
	for r in pr.get("custom_recheck_items", []):
		if r.purchase_receipt_item and (not pr_item_names or r.purchase_receipt_item in pr_item_names):
			existing_by_pr_item.setdefault(r.purchase_receipt_item, []).append(r)
		elif r.item_code:
			existing_fallback.setdefault(r.item_code, []).append(r)

	synced_rows = []
	for itm in pr.items:
		existing_row = None
		if itm.name and existing_by_pr_item.get(itm.name):
			existing_row = existing_by_pr_item[itm.name].pop(0)
		elif existing_fallback.get(itm.item_code):
			existing_row = existing_fallback[itm.item_code].pop(0)

		if existing_row and existing_row.get("recheck_reason") and not itm.get("custom_recheck_reason"):
			itm.custom_recheck_reason = existing_row.recheck_reason

		sc = pop_matching_sc_row(itm, sc_by_pr_item, sc_fallback_by_item)
		sc_qty = flt(sc.get("received_qty")) if sc else 0.0
		sc_bin = (
			(sc.get("scanned_bin") or sc.get("accepted_warehouse") or sc.get("target_warehouse"))
			if sc
			else None
		) or itm.warehouse
		reason = itm.get("custom_recheck_reason") or (existing_row.recheck_reason if existing_row else "") or ""

		if sc:
			sc_pr_qty = flt(sc.get("pr_received_qty"))
			if sc_pr_qty > 0:
				pr_qty = sc_pr_qty
			elif existing_row:
				pr_qty = flt(existing_row.qty)
			else:
				pr_qty = 0.0
		else:
			pr_qty = flt(itm.qty)

		if existing_row:
			existing_row.purchase_receipt_item = itm.name
			existing_row.item_code = itm.item_code
			existing_row.item_name = itm.item_name
			existing_row.qty = pr_qty
			existing_row.confirmed_qty = sc_qty
			existing_row.warehouse = sc_bin
			existing_row.recheck_reason = reason
			synced_rows.append(existing_row)
		else:
			synced_rows.append({
				"purchase_receipt_item": itm.name,
				"item_code": itm.item_code,
				"item_name": itm.item_name,
				"qty": pr_qty,
				"confirmed_qty": sc_qty,
				"warehouse": sc_bin,
				"recheck_reason": reason,
			})

	pr.set("custom_recheck_items", synced_rows)


@frappe.whitelist()
def sync_pr_recheck_items(purchase_receipt):
	"""Populates or updates the standard child table custom_recheck_items on Purchase Receipt."""
	if not purchase_receipt:
		return {"success": False, "message": "Purchase Receipt is required."}

	pr = frappe.get_doc("Purchase Receipt", purchase_receipt)
	_sync_recheck_rows_on_doc(pr)

	if pr.docstatus == 0:
		pr.flags.ignore_permissions = True
		pr.flags.ignore_validate = True
		pr.save()

	return {"success": True, "count": len(pr.get("custom_recheck_items", []))}


def sync_pr_recheck_items_on_save(doc, method=None):
	"""Hook on Purchase Receipt validate to populate and sync custom_recheck_items during Save."""
	if doc.docstatus != 0 or not doc.get("items"):
		return

	_sync_recheck_rows_on_doc(doc)


@frappe.whitelist()
def mark_selected_for_recheck(purchase_receipt, items_data):
	"""Marks given items as Needs Recheck in both PR Item and Recheck Item child tables."""
	if not purchase_receipt:
		frappe.throw(_("Purchase Receipt is required."))

	if isinstance(items_data, str):
		items_data = json.loads(items_data)

	pr = frappe.get_doc("Purchase Receipt", purchase_receipt)
	if pr.docstatus != 0:
		frappe.throw(_("Only Draft Purchase Receipts can be modified."))

	updated_count = 0
	pr_item_targets = set()
	recheck_row_targets = set()
	item_code_targets = set()
	reason_by_pr_item = {}
	reason_by_recheck_row = {}
	reason_by_item_code = {}

	recheck_to_pr_item = {
		r.name: r.purchase_receipt_item
		for r in pr.get("custom_recheck_items", [])
		if r.name and r.purchase_receipt_item
	}

	for d in items_data:
		reason = d.get("recheck_reason") or "Quantity Discrepancy"
		pr_item_id = d.get("purchase_receipt_item") or recheck_to_pr_item.get(d.get("name"))
		recheck_row_id = d.get("name")
		if pr_item_id:
			pr_item_targets.add(pr_item_id)
			reason_by_pr_item[pr_item_id] = reason
		elif recheck_row_id:
			recheck_row_targets.add(recheck_row_id)
			reason_by_recheck_row[recheck_row_id] = reason
		elif d.get("item_code"):
			item_code_targets.add(d.get("item_code"))
			reason_by_item_code[d.get("item_code")] = reason

	# Update pr.items strictly by row name unless only item_code was supplied
	for itm in pr.items:
		matched_reason = None
		if itm.name in pr_item_targets:
			matched_reason = reason_by_pr_item.get(itm.name)
		elif not pr_item_targets and itm.item_code in item_code_targets:
			matched_reason = reason_by_item_code.get(itm.item_code)

		if matched_reason is not None:
			itm.custom_recheck = 1
			itm.custom_recheck_status = "Needs Recheck"
			itm.custom_recheck_reason = matched_reason or "Quantity Discrepancy"
			updated_count += 1

	# Update pr.custom_recheck_items strictly by purchase_receipt_item or recheck row name
	for r in pr.get("custom_recheck_items", []):
		matched_reason = None
		if r.purchase_receipt_item in pr_item_targets:
			matched_reason = reason_by_pr_item.get(r.purchase_receipt_item)
		elif r.name in recheck_row_targets:
			matched_reason = reason_by_recheck_row.get(r.name)
		elif not pr_item_targets and not recheck_row_targets and r.item_code in item_code_targets:
			matched_reason = reason_by_item_code.get(r.item_code)

		if matched_reason is not None:
			r.recheck_reason = matched_reason or "Quantity Discrepancy"

	# Also reset verification in linked Draft Stock Confirmation so worker must re-verify
	draft_sc = frappe.db.get_value(
		"Stock Confirmation",
		{"purchase_receipt": purchase_receipt, "docstatus": 0},
		"name",
	)
	if draft_sc:
		sc_doc = frappe.get_doc("Stock Confirmation", draft_sc)
		sc_updated = False
		for sc_row in sc_doc.items:
			is_match = (
				(sc_row.purchase_receipt_item and sc_row.purchase_receipt_item in pr_item_targets)
				or (not sc_row.purchase_receipt_item and sc_row.item_code in item_code_targets)
			)
			if is_match:
				sc_row.item_scanned = 0
				sc_row.location_scanned = 0
				sc_row.verification_status = "Pending"
				sc_updated = True
		if sc_updated:
			sc_doc.flags.ignore_permissions = True
			sc_doc.save()

	if updated_count:
		pr.flags.ignore_permissions = True
		pr.save()

	return {"success": True, "updated_count": updated_count}


@frappe.whitelist()
def exclude_items_from_pr(purchase_receipt, item_names):
	"""Removes selected items from the Draft Purchase Receipt so they stay pending on the PO."""
	if not purchase_receipt:
		frappe.throw(_("Purchase Receipt is required."))

	if isinstance(item_names, str):
		item_names = json.loads(item_names)

	if not item_names:
		frappe.throw(_("No items selected to exclude."))

	pr = frappe.get_doc("Purchase Receipt", purchase_receipt)
	if pr.docstatus != 0:
		frappe.throw(_("Only Draft Purchase Receipts can be modified."))

	name_set = set(item_names)
	recheck_row_pr_items = {
		r.purchase_receipt_item
		for r in pr.get("custom_recheck_items", [])
		if r.name in name_set and r.purchase_receipt_item
	}
	target_pr_names = name_set | recheck_row_pr_items
	has_row_matches = any(row.name in target_pr_names for row in pr.items)

	original_count = len(pr.items)
	if has_row_matches:
		excluded_pr_names = {row.name for row in pr.items if row.name in target_pr_names}
		remaining_items = [row for row in pr.items if row.name not in excluded_pr_names]
	else:
		excluded_pr_names = {row.name for row in pr.items if row.item_code in name_set}
		remaining_items = [row for row in pr.items if row.name not in excluded_pr_names]

	if not remaining_items:
		frappe.throw(
			_("Cannot exclude all items from the Purchase Receipt. At least one item must remain.")
		)

	pr.items = remaining_items

	if pr.get("custom_recheck_items"):
		pr.custom_recheck_items = [
			r
			for r in pr.custom_recheck_items
			if r.name not in name_set
			and r.purchase_receipt_item not in excluded_pr_names
			and (has_row_matches or r.item_code not in name_set)
		]

	pr.flags.ignore_permissions = True
	pr.save()

	# Also remove from any Draft Stock Confirmation
	draft_sc = frappe.db.get_value(
		"Stock Confirmation",
		{"purchase_receipt": purchase_receipt, "docstatus": 0},
		"name",
	)
	if draft_sc:
		sc_doc = frappe.get_doc("Stock Confirmation", draft_sc)
		sc_doc.items = [
			r
			for r in sc_doc.items
			if r.purchase_receipt_item not in excluded_pr_names
			and (has_row_matches or r.item_code not in name_set)
		]
		sc_doc.flags.ignore_permissions = True
		sc_doc.save()

	excluded_count = original_count - len(remaining_items)
	return {
		"success": True,
		"excluded_count": excluded_count,
		"message": _(
			"Excluded {0} item(s) from Purchase Receipt {1}. They remain pending on the Purchase Order for the next delivery."
		).format(excluded_count, purchase_receipt),
	}


@frappe.whitelist()
def mark_item_not_in_delivery(purchase_receipt, item_code=None, purchase_receipt_item=None):
	"""Called from Mobile Putaway Scan when a worker marks an item as not arrived."""
	if not purchase_receipt or (not item_code and not purchase_receipt_item):
		return {"success": False}

	pr = frappe.get_doc("Purchase Receipt", purchase_receipt)
	if pr.docstatus != 0:
		return {"success": False, "message": "PR is not in Draft mode."}

	updated = False
	matched_pr_names = set()
	for row in pr.items:
		is_match = (
			row.name == purchase_receipt_item
			if purchase_receipt_item
			else row.item_code == item_code
		)
		if is_match:
			row.custom_recheck = 1
			row.custom_recheck_status = "Not in Delivery"
			row.custom_recheck_reason = "Not in Shipment (Coming Later)"
			matched_pr_names.add(row.name)
			updated = True

	for r in pr.get("custom_recheck_items", []):
		is_match = (
			r.purchase_receipt_item in matched_pr_names
			if purchase_receipt_item and matched_pr_names
			else r.item_code == item_code
		)
		if is_match:
			r.recheck_reason = "Not in Shipment (Coming Later)"
			updated = True

	if updated:
		pr.flags.ignore_permissions = True
		pr.flags.ignore_validate = True
		pr.save()

		draft_sc = frappe.db.get_value(
			"Stock Confirmation",
			{"purchase_receipt": purchase_receipt, "docstatus": 0},
			"name",
		)
		if draft_sc:
			sc_doc = frappe.get_doc("Stock Confirmation", draft_sc)
			sc_doc.items = [
				r
				for r in sc_doc.items
				if not (
					r.purchase_receipt_item in matched_pr_names
					if purchase_receipt_item and matched_pr_names
					else r.item_code == item_code
				)
			]
			sc_doc.flags.ignore_permissions = True
			sc_doc.flags.ignore_validate = True
			sc_doc.save()

	return {"success": True}
