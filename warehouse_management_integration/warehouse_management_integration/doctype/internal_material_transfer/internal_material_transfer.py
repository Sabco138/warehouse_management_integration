# Copyright (c) 2026, Angel and contributors
# For license information, please see license.txt

import json
import time
import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import cint, flt, get_link_to_form


class InternalMaterialTransfer(Document):
	def validate(self):
		self.validate_warehouse_groups()
		self.validate_material_request()
		self.validate_customer()
		self.validate_and_calculate_items()

	def validate_customer(self):
		if not self.get("customer"):
			frappe.throw(_("Please select an Internal Customer."))

		cust = frappe.db.get_value(
			"Customer",
			self.customer,
			["name", "is_internal_customer", "disabled"],
			as_dict=True,
		)
		if not cust:
			frappe.throw(_("Customer {0} not found.").format(self.customer))
		if cust.disabled:
			frappe.throw(_("Customer {0} is disabled.").format(self.customer))
		if not cust.is_internal_customer:
			frappe.throw(
				_("Customer {0} must have 'Is Internal Customer' enabled.").format(self.customer)
			)

		if self.company and not frappe.db.exists(
			"Allowed To Transact With",
			{"parenttype": "Customer", "parent": self.customer, "company": self.company},
		):
			frappe.throw(
				_(
					"Internal Customer {0} is not allowed to transact with Company {1}. Add {1} in the customer's 'Allowed To Transact With' table."
				).format(frappe.bold(self.customer), frappe.bold(self.company))
			)

	def validate_warehouse_groups(self):
		if not self.source_warehouse_group:
			frappe.throw(_("Please select a Source Warehouse Group."))

		if not self.target_warehouse_group:
			frappe.throw(_("Please select a Target Warehouse Group."))

		if self.source_warehouse_group == self.target_warehouse_group:
			frappe.throw(_("Source Warehouse Group and Target Warehouse Group cannot be the same."))

		# Verify source is a group warehouse
		src_is_group = frappe.db.get_value("Warehouse", self.source_warehouse_group, "is_group")
		if not src_is_group:
			frappe.throw(
				_("Source Warehouse '{0}' must be a Group Warehouse (is_group = 1).").format(
					self.source_warehouse_group
				)
			)

		# Verify target is a group warehouse
		tgt_is_group = frappe.db.get_value("Warehouse", self.target_warehouse_group, "is_group")
		if not tgt_is_group:
			frappe.throw(
				_("Target Warehouse '{0}' must be a Group Warehouse (is_group = 1).").format(
					self.target_warehouse_group
				)
			)

	def validate_material_request(self):
		if not self.material_request:
			frappe.throw(_("Please select a Material Request."))

		mr = frappe.db.get_value(
			"Material Request",
			self.material_request,
			["docstatus", "material_request_type", "company"],
			as_dict=True,
		)
		if not mr:
			frappe.throw(_("Material Request {0} not found.").format(self.material_request))

		if mr.docstatus != 1:
			frappe.throw(_("Material Request {0} must be submitted.").format(self.material_request))

		if mr.material_request_type != "Material Transfer":
			frappe.throw(
				_("Material Request {0} must have Purpose 'Material Transfer'.").format(
					self.material_request
				)
			)

		per_ordered = flt(frappe.db.get_value("Material Request", self.material_request, "per_ordered"))
		if per_ordered >= 100.0:
			frappe.throw(
				_("Material Request {0} has already been fully transferred (100% completed).").format(
					self.material_request
				)
			)

		if mr.company and not self.company:
			self.company = mr.company

	def set_default_transit_warehouse(self):
		if not self.in_transit_warehouse:
			transit_wh = frappe.db.get_value(
				"Warehouse",
				{"warehouse_type": "Transit", "company": self.company, "disabled": 0},
				"name",
			)
			if transit_wh:
				self.in_transit_warehouse = transit_wh

	def validate_and_calculate_items(self):
		if not self.items:
			frappe.throw(_("Please add items to transfer."))

		# Cache descendant leaf warehouses for source_warehouse_group
		group_node = frappe.db.get_value(
			"Warehouse", self.source_warehouse_group, ["lft", "rgt"], as_dict=True
		)
		valid_leaf_bins = set()
		if group_node:
			valid_leaf_bins = set(
				frappe.db.get_list(
					"Warehouse",
					filters={
						"lft": [">=", group_node.lft],
						"rgt": ["<=", group_node.rgt],
						"is_group": 0,
						"disabled": 0,
					},
					pluck="name",
				)
			)

		# Re-fetch live Bin availability (actual_qty - reserved_stock) before validating transfer_qty
		live_avail_map = (
			_get_live_bin_availability_map(self.items) if not self.get("sales_order") else None
		)
		bin_transfer_totals = {}
		total_transfer_qty = 0.0

		for row in self.items:
			row.target_warehouse_group = self.target_warehouse_group
			row.requested_qty = flt(row.requested_qty)
			row.transfer_qty = flt(row.transfer_qty)
			if live_avail_map is not None and row.get("item_code") and row.get("source_bin"):
				row.available_qty = live_avail_map.get((row.item_code, row.source_bin), 0.0)
			else:
				row.available_qty = flt(row.available_qty)
			row.difference_qty = row.transfer_qty - row.requested_qty

			if row.transfer_qty > 0:
				if not row.source_bin:
					frappe.throw(
						_("Row {0}: Source Bin is required for item {1} when Transfer Qty > 0.").format(
							row.idx, row.item_code
						)
					)

				bin_is_group = frappe.db.get_value("Warehouse", row.source_bin, "is_group")
				if bin_is_group:
					frappe.throw(
						_(
							"Row {0}: Source Bin '{1}' cannot be a Group Warehouse. It must be a leaf bin."
						).format(row.idx, row.source_bin)
					)

				if valid_leaf_bins and row.source_bin not in valid_leaf_bins:
					frappe.throw(
						_(
							"Row {0}: Source Bin '{1}' does not belong to Source Warehouse Group '{2}'."
						).format(row.idx, row.source_bin, self.source_warehouse_group)
					)

				if flt(row.transfer_qty, 6) > flt(row.available_qty, 6):
					frappe.throw(
						_(
							"Row {0}: Transfer Qty ({1}) cannot exceed Available Qty ({2}) in bin '{3}' for item {4}."
						).format(
							row.idx,
							row.transfer_qty,
							row.available_qty,
							row.source_bin,
							row.item_code,
						)
					)

				bin_key = (row.item_code, row.source_bin)
				bin_transfer_totals[bin_key] = bin_transfer_totals.get(bin_key, 0.0) + row.transfer_qty
				if flt(bin_transfer_totals[bin_key], 6) > flt(row.available_qty, 6):
					frappe.throw(
						_(
							"Total Transfer Qty ({0}) for item {1} in bin '{2}' exceeds live Available Qty ({3})."
						).format(
							bin_transfer_totals[bin_key],
							row.item_code,
							row.source_bin,
							row.available_qty,
						)
					)

				total_transfer_qty += row.transfer_qty

		# Validate that total transfer quantity for each MR item does not exceed remaining unfulfilled quantity
		mr_transfer_totals = {}
		for row in self.items:
			if row.material_request_item and row.transfer_qty > 0:
				mr_transfer_totals[row.material_request_item] = (
					mr_transfer_totals.get(row.material_request_item, 0.0) + flt(row.transfer_qty)
				)

		for mr_item_id, total_xfer in mr_transfer_totals.items():
			mr_item_info = frappe.db.get_value(
				"Material Request Item",
				mr_item_id,
				["item_code", "qty", "ordered_qty"],
				as_dict=True,
			)
			if mr_item_info:
				already_used = get_already_allocated_mr_qty(
					mr_item_id, mr_item_info.ordered_qty, exclude_imt=self.name
				)
				allowed_pending = max(0.0, flt(mr_item_info.qty) - already_used)
				if total_xfer > allowed_pending:
					frappe.throw(
						_(
							"Total Transfer Qty ({0}) for item '{1}' cannot be greater than remaining requested quantity ({2}) in Material Request {3} (Total Requested: {4}, Already Allocated/Transferred: {5})."
						).format(
							total_xfer,
							mr_item_info.item_code,
							allowed_pending,
							self.material_request,
							mr_item_info.qty,
							already_used,
						)
					)

		if self.docstatus == 1 and total_transfer_qty <= 0:
			frappe.throw(_("Cannot submit transfer when total Transfer Qty is 0."))

	def on_submit(self):
		self.db_set("status", "Submitted")
		self.make_sales_order()

	def make_sales_order(self):
		"""Creates and submits a Sales Order for the Internal Customer and reserves qty in Source Bin."""
		if self.get("sales_order"):
			frappe.msgprint(_("Sales Order {0} is already created.").format(self.sales_order))
			return

		so = frappe.new_doc("Sales Order")
		so.customer = self.customer
		so.company = self.company
		so.transaction_date = self.posting_date
		so.delivery_date = self.posting_date
		so.reserve_stock = 1

		has_items = False
		for row in self.items:
			if flt(row.transfer_qty) > 0:
				has_items = True
				so.append(
					"items",
					{
						"item_code": row.item_code,
						"item_name": row.item_name,
						"description": row.description or row.item_name,
						"qty": flt(row.transfer_qty),
						"uom": row.stock_uom,
						"stock_uom": row.stock_uom,
						"conversion_factor": flt(row.conversion_factor) or 1.0,
						"warehouse": row.source_bin,
						"delivery_date": self.posting_date,
						"reserve_stock": 1,
						"material_request": self.material_request,
						"material_request_item": row.material_request_item,
					},
				)

		if not has_items:
			frappe.throw(_("No items with Transfer Qty > 0 to create Sales Order."))

		so.flags.from_internal_material_transfer = True
		so.set_missing_values()
		# Keep per-row Source Bin warehouses rather than overwriting with header set_warehouse
		so.set_warehouse = None
		if frappe.get_meta("Sales Order").has_field("sales_person") and not so.get("sales_person"):
			default_sp = _get_default_sales_person(self.customer)
			if default_sp:
				so.sales_person = default_sp
		for so_item in so.items:
			if flt(so_item.rate) <= 0:
				fallback_rate = _get_imt_so_fallback_rate(
					so_item.item_code, so_item.warehouse, so_item.conversion_factor
				)
				so_item.price_list_rate = fallback_rate
				so_item.rate = fallback_rate
		so.insert()
		so.submit()

		self.db_set("sales_order", so.name)
		self.db_set("status", "Reserved")

		link = get_link_to_form("Sales Order", so.name)
		frappe.msgprint(
			_("Sales Order {0} created and stock reserved in Source Bin(s).").format(link),
			alert=True,
		)

	def on_cancel(self):
		if self.get("stock_entry"):
			se_docstatus = frappe.db.get_value("Stock Entry", self.stock_entry, "docstatus")
			if se_docstatus == 1:
				se = frappe.get_doc("Stock Entry", self.stock_entry)
				se.flags.ignore_links = True
				se.cancel()

		if self.get("sales_order"):
			so_docstatus = frappe.db.get_value("Sales Order", self.sales_order, "docstatus")
			if so_docstatus == 1:
				so = frappe.get_doc("Sales Order", self.sales_order)
				so.flags.ignore_links = True
				so.cancel()

		self.db_set("status", "Cancelled")


def _get_live_bin_availability_map(rows):
	"""Returns {(item_code, warehouse): available_qty} using actual_qty - reserved_stock."""
	item_codes = list({r.item_code for r in rows if r.get("item_code") and r.get("source_bin")})
	warehouses = list({r.source_bin for r in rows if r.get("item_code") and r.get("source_bin")})
	if not item_codes or not warehouses:
		return {}

	bins = frappe.get_all(
		"Bin",
		filters={"item_code": ["in", item_codes], "warehouse": ["in", warehouses]},
		fields=["item_code", "warehouse", "actual_qty", "reserved_stock"],
	)
	return {
		(b.item_code, b.warehouse): max(0.0, flt(b.actual_qty) - flt(b.reserved_stock))
		for b in bins
	}


def _get_imt_so_fallback_rate(item_code, warehouse=None, conversion_factor=1.0):
	"""Returns a positive valuation/selling rate for temporary IMT reservation Sales Orders."""
	cf = flt(conversion_factor) or 1.0
	if warehouse:
		bin_val = flt(
			frappe.db.get_value(
				"Bin", {"item_code": item_code, "warehouse": warehouse}, "valuation_rate"
			)
		)
		if bin_val > 0:
			return bin_val * cf

	item_vals = frappe.db.get_value(
		"Item",
		item_code,
		["valuation_rate", "last_purchase_rate", "standard_rate"],
		as_dict=True,
	)
	if item_vals:
		for field in ("valuation_rate", "last_purchase_rate", "standard_rate"):
			val = flt(item_vals.get(field))
			if val > 0:
				return val * cf

	price_list_rate = flt(
		frappe.db.get_value(
			"Item Price",
			{"item_code": item_code, "selling": 1, "price_list_rate": [">", 0]},
			"price_list_rate",
		)
	)
	if price_list_rate > 0:
		return price_list_rate * cf

	return 1.0


def _get_default_sales_person(customer=None):
	"""Resolves a Sales Person when the Sales Order schema requires `sales_person`."""
	if customer:
		cust_sp = frappe.db.get_value(
			"Sales Team",
			{"parenttype": "Customer", "parent": customer},
			"sales_person",
			order_by="idx asc",
		)
		if cust_sp:
			return cust_sp

	emp = frappe.db.get_value(
		"Employee", {"user_id": frappe.session.user, "status": "Active"}, "name"
	)
	if emp:
		emp_sp = frappe.db.get_value(
			"Sales Person", {"employee": emp, "enabled": 1}, "name"
		)
		if emp_sp:
			return emp_sp

	return (
		frappe.db.get_value("Sales Person", {"enabled": 1, "is_group": 0}, "name")
		or frappe.db.get_value("Sales Person", {"enabled": 1}, "name")
	)


@frappe.whitelist()
def convert_to_stock_entry(internal_material_transfer):
	"""Creates a Draft Stock Entry (Material Transfer) from Source Bin(s) to Transit Warehouse."""
	if not internal_material_transfer:
		frappe.throw(_("Internal Material Transfer is required."))

	# Lock the IMT row to prevent duplicate Stock Entries from rapid double-clicks
	locked_imt = frappe.db.get_value(
		"Internal Material Transfer",
		internal_material_transfer,
		["docstatus", "stock_entry"],
		for_update=True,
		as_dict=True,
	)
	if not locked_imt:
		frappe.throw(_("Internal Material Transfer {0} not found.").format(internal_material_transfer))

	imt = frappe.get_doc("Internal Material Transfer", internal_material_transfer)
	if imt.docstatus != 1:
		frappe.throw(_("Internal Material Transfer {0} must be submitted first.").format(imt.name))

	if imt.get("stock_entry") and frappe.db.exists("Stock Entry", imt.stock_entry):
		return {"stock_entry": imt.stock_entry}

	transit_wh = imt.get("in_transit_warehouse") or frappe.db.get_value(
		"Warehouse",
		{"warehouse_type": "Transit", "company": imt.company, "disabled": 0},
		"name",
	)
	if not transit_wh:
		frappe.throw(
			_(
				"No active Transit Warehouse found for Company {0}. Please create a Warehouse with Warehouse Type 'Transit'."
			).format(frappe.bold(imt.company))
		)

	se = frappe.new_doc("Stock Entry")
	se.purpose = "Material Transfer"
	se.stock_entry_type = "Material Transfer"
	se.company = imt.company
	se.posting_date = imt.posting_date or frappe.utils.nowdate()
	se.add_to_transit = 1
	se.to_warehouse = transit_wh
	se.material_request = imt.material_request

	source_bins = []
	default_cc = _get_imt_default_cost_center(imt)
	for row in imt.items:
		if flt(row.transfer_qty) > 0:
			source_bins.append(row.source_bin)
			row_cc = _get_imt_row_cost_center(imt, row, default_cc)
			item_dict = {
				"item_code": row.item_code,
				"item_name": row.item_name,
				"description": row.description or row.item_name,
				"qty": flt(row.transfer_qty),
				"transfer_qty": flt(row.transfer_qty),
				"stock_uom": row.stock_uom,
				"uom": row.stock_uom,
				"conversion_factor": flt(row.conversion_factor) or 1.0,
				"s_warehouse": row.source_bin,
				"t_warehouse": transit_wh,
				"material_request": imt.material_request,
				"material_request_item": row.material_request_item,
			}
			if row_cc:
				item_dict["cost_center"] = row_cc
			se.append("items", item_dict)

	if default_cc and frappe.get_meta("Stock Entry").has_field("cost_center") and not se.get("cost_center"):
		se.cost_center = default_cc

	if not source_bins:
		frappe.throw(_("No items with Transfer Qty > 0 to convert to Stock Entry."))

	unique_bins = set(b for b in source_bins if b)
	if len(unique_bins) == 1:
		se.from_warehouse = next(iter(unique_bins))

	se.insert()
	imt.db_set("stock_entry", se.name)

	return {"stock_entry": se.name}


def _get_imt_default_cost_center(imt):
	"""Resolves a valid Cost Center for Stock Entry rows when Company.cost_center is empty."""
	from erpnext import get_default_cost_center

	for wh in (imt.get("source_warehouse_group"), imt.get("target_warehouse_group")):
		if wh and frappe.db.exists("Cost Center", {"name": wh, "company": imt.company, "is_group": 0, "disabled": 0}):
			return wh

	cc = get_default_cost_center(imt.company)
	if cc:
		return cc

	return frappe.db.get_value(
		"Cost Center", {"company": imt.company, "is_group": 0, "disabled": 0}, "name"
	)


def _get_imt_row_cost_center(imt, row, default_cc=None):
	if row.get("material_request_item"):
		mr_cc = frappe.db.get_value("Material Request Item", row.material_request_item, "cost_center")
		if mr_cc:
			return mr_cc

	if row.get("source_bin") and frappe.db.exists(
		"Cost Center", {"name": row.source_bin, "company": imt.company, "is_group": 0, "disabled": 0}
	):
		return row.source_bin

	return default_cc


def release_reserved_stock_for_stock_entry(doc, method=None):
	"""Before Stock Entry submits, release any Stock Reservation Entry held by the linked Sales Order."""
	imt = frappe.db.get_value(
		"Internal Material Transfer",
		{"stock_entry": doc.name, "docstatus": 1},
		["name", "sales_order"],
		as_dict=True,
	)
	if not imt or not imt.sales_order:
		return

	if frappe.db.exists(
		"Stock Reservation Entry",
		{"voucher_type": "Sales Order", "voucher_no": imt.sales_order, "docstatus": 1},
	):
		from erpnext.stock.doctype.stock_reservation_entry.stock_reservation_entry import (
			cancel_stock_reservation_entries,
		)

		cancel_stock_reservation_entries(
			voucher_type="Sales Order",
			voucher_no=imt.sales_order,
			notify=False,
		)


def sync_imt_on_stock_entry_submit(doc, method=None):
	"""Marks linked Internal Material Transfer as Transferred and schedules delayed Sales Order cancellation."""
	imt = frappe.db.get_value(
		"Internal Material Transfer",
		{"stock_entry": doc.name, "docstatus": 1},
		["name", "sales_order"],
		as_dict=True,
	)
	if imt:
		frappe.db.set_value("Internal Material Transfer", imt.name, "status", "Transferred")
		if imt.sales_order:
			frappe.enqueue(
				"warehouse_management_integration.warehouse_management_integration.doctype.internal_material_transfer.internal_material_transfer.cancel_linked_sales_order_after_transfer",
				queue="short",
				enqueue_after_commit=True,
				deduplicate=True,
				job_id=f"imt-cancel-so-{imt.sales_order}",
				sales_order=imt.sales_order,
				imt_name=imt.name,
				delay_seconds=3,
			)


def cancel_linked_sales_order_after_transfer(sales_order, imt_name=None, delay_seconds=3):
	"""Background task: waits briefly after Stock Entry commit, then cancels the reservation Sales Order
	with zero DB lock overlap.
	"""
	if delay_seconds and delay_seconds > 0:
		time.sleep(float(delay_seconds))

	if not sales_order or not frappe.db.exists("Sales Order", sales_order):
		return

	# Ensure the IMT & its Stock Entry are still submitted before cancelling the SO
	if imt_name:
		imt_info = frappe.db.get_value(
			"Internal Material Transfer",
			imt_name,
			["docstatus", "stock_entry"],
			as_dict=True,
		)
		if not imt_info or imt_info.docstatus != 1 or not imt_info.stock_entry:
			return
		se_docstatus = frappe.db.get_value("Stock Entry", imt_info.stock_entry, "docstatus")
		if se_docstatus != 1:
			return

	so = frappe.get_doc("Sales Order", sales_order)
	if so.docstatus != 1:
		return

	if flt(so.per_delivered) > 0 or flt(so.per_billed) > 0:
		return

	try:
		so.flags.ignore_links = True
		so.cancel()
		frappe.db.commit()
	except Exception:
		frappe.db.rollback()
		frappe.log_error(
			title=f"Delayed Sales Order Cancel Failed ({sales_order})",
			message=frappe.get_traceback(),
		)


def sync_imt_on_stock_entry_cancel(doc, method=None):
	"""Clears stock_entry link on active Internal Material Transfer if Stock Entry is deleted or cancelled."""
	imt = frappe.db.get_value(
		"Internal Material Transfer",
		{"stock_entry": doc.name, "docstatus": 1},
		["name", "sales_order"],
		as_dict=True,
	)
	if imt:
		so_active = bool(
			imt.sales_order
			and frappe.db.get_value("Sales Order", imt.sales_order, "docstatus") == 1
		)
		new_status = "Reserved" if so_active else "Submitted"
		frappe.db.set_value(
			"Internal Material Transfer",
			imt.name,
			{"stock_entry": None, "status": new_status},
		)


def get_already_allocated_mr_qty(mr_item_name, ordered_qty=0.0, exclude_imt=None):
	"""Returns the max of Material Request ordered_qty and active submitted IMT transfer_qty."""
	conditions = ["imti.material_request_item = %s", "imt.docstatus = 1"]
	params = [mr_item_name]
	if exclude_imt:
		conditions.append("imt.name != %s")
		params.append(exclude_imt)
	where = " AND ".join(conditions)
	imt_total = frappe.db.sql(
		f"""
		SELECT COALESCE(SUM(imti.transfer_qty), 0)
		FROM `tabInternal Material Transfer Item` imti
		JOIN `tabInternal Material Transfer` imt ON imt.name = imti.parent
		WHERE {where}
		""",
		params,
	)[0][0]
	return max(flt(ordered_qty), flt(imt_total))


@frappe.whitelist()
def get_items_from_material_request(
	material_request, source_warehouse_group, target_warehouse_group=None, current_doc=None
):
	"""
	Fetches items from Material Request and finds available stock in leaf warehouses
	under source_warehouse_group. If stock is spread across multiple bins, creates
	multiple rows splitting the transfer qty accordingly.
	"""
	if not material_request or not source_warehouse_group:
		return []

	# Get all leaf warehouses under source_warehouse_group
	group_node = frappe.db.get_value(
		"Warehouse", source_warehouse_group, ["lft", "rgt"], as_dict=True
	)
	if not group_node:
		frappe.throw(_("Source Warehouse Group '{0}' not found.").format(source_warehouse_group))

	leaf_warehouses = frappe.db.get_list(
		"Warehouse",
		filters={
			"lft": [">=", group_node.lft],
			"rgt": ["<=", group_node.rgt],
			"is_group": 0,
			"disabled": 0,
		},
		pluck="name",
		order_by="name asc",
	)

	if not leaf_warehouses:
		frappe.msgprint(
			_("No leaf storage bins found under Source Warehouse Group '{0}'.").format(
				source_warehouse_group
			),
			alert=True,
		)

	# Fetch Material Request Items
	mr_items = frappe.get_all(
		"Material Request Item",
		filters={"parent": material_request},
		fields=[
			"name",
			"item_code",
			"item_name",
			"description",
			"qty",
			"ordered_qty",
			"uom",
			"stock_uom",
			"warehouse",
		],
		order_by="idx asc",
	)

	result_rows = []

	for mr_item in mr_items:
		mr_qty = flt(mr_item.qty)
		already_ordered = get_already_allocated_mr_qty(
			mr_item.name, mr_item.ordered_qty, exclude_imt=current_doc
		)
		pending_qty = max(0.0, mr_qty - already_ordered)

		if pending_qty <= 0:
			continue

		requested_qty = pending_qty
		remaining_needed = requested_qty

		# Find available stock in leaf bins
		bins = []
		if leaf_warehouses:
			bins = frappe.get_all(
				"Bin",
				filters={
					"item_code": mr_item.item_code,
					"warehouse": ["in", leaf_warehouses],
				},
				fields=["warehouse", "actual_qty", "reserved_stock"],
				order_by="actual_qty desc",
			)

		available_bins = []
		for b in bins:
			avail = max(0.0, flt(b.actual_qty) - flt(b.reserved_stock))
			if avail > 0:
				available_bins.append({"warehouse": b.warehouse, "available_qty": avail})

		# Prioritize: 1) MR item's warehouse, 2) Item Storage Location priority, 3) highest available qty
		if available_bins:
			from warehouse_management_integration.api.item import get_item_storage_locations

			storage_locs = get_item_storage_locations(mr_item.item_code)
			priority_map = {
				loc.default_storage_warehouse: idx
				for idx, loc in enumerate(storage_locs)
				if loc.default_storage_warehouse
			}
			available_bins.sort(
				key=lambda b: (
					0 if b["warehouse"] == mr_item.warehouse else 1,
					priority_map.get(b["warehouse"], 9999),
					-b["available_qty"],
					b["warehouse"],
				)
			)

		default_empty_bin = (
			mr_item.warehouse
			if mr_item.warehouse and mr_item.warehouse in leaf_warehouses
			else (leaf_warehouses[0] if leaf_warehouses else None)
		)

		if available_bins:
			for b in available_bins:
				if remaining_needed <= 0:
					break

				alloc_transfer = min(b["available_qty"], remaining_needed)
				alloc_req = alloc_transfer
				remaining_needed -= alloc_transfer

				result_rows.append(
					{
						"item_code": mr_item.item_code,
						"item_name": mr_item.item_name,
						"description": mr_item.description,
						"material_request_item": mr_item.name,
						"source_bin": b["warehouse"],
						"target_warehouse_group": target_warehouse_group,
						"requested_qty": alloc_req,
						"available_qty": b["available_qty"],
						"transfer_qty": alloc_transfer,
						"difference_qty": 0.0,
						"stock_uom": mr_item.stock_uom or mr_item.uom,
						"conversion_factor": 1.0,
					}
				)

			# If there is remaining unfulfilled quantity after checking all bins
			if remaining_needed > 0:
				if result_rows and result_rows[-1]["item_code"] == mr_item.item_code:
					# Add the remaining shortfall to the last row's requested_qty
					result_rows[-1]["requested_qty"] += remaining_needed
					result_rows[-1]["difference_qty"] = (
						result_rows[-1]["transfer_qty"] - result_rows[-1]["requested_qty"]
					)
				else:
					# No bin was used yet
					result_rows.append(
						{
							"item_code": mr_item.item_code,
							"item_name": mr_item.item_name,
							"description": mr_item.description,
							"material_request_item": mr_item.name,
							"source_bin": default_empty_bin,
							"target_warehouse_group": target_warehouse_group,
							"requested_qty": requested_qty,
							"available_qty": 0.0,
							"transfer_qty": 0.0,
							"difference_qty": -requested_qty,
							"stock_uom": mr_item.stock_uom or mr_item.uom,
							"conversion_factor": 1.0,
						}
					)
		else:
			# No available stock in any bin under this source group
			result_rows.append(
				{
					"item_code": mr_item.item_code,
					"item_name": mr_item.item_name,
					"description": mr_item.description,
					"material_request_item": mr_item.name,
					"source_bin": default_empty_bin,
					"target_warehouse_group": target_warehouse_group,
					"requested_qty": requested_qty,
					"available_qty": 0.0,
					"transfer_qty": 0.0,
					"difference_qty": -requested_qty,
					"stock_uom": mr_item.stock_uom or mr_item.uom,
					"conversion_factor": 1.0,
				}
			)

	if not result_rows and mr_items:
		frappe.msgprint(
			_("All items in Material Request '{0}' have already been fully transferred.").format(
				material_request
			),
			indicator="orange",
			title=_("Already Transferred"),
		)

	return result_rows


@frappe.whitelist()
def get_target_warehouse_group_from_mr(material_request):
	"""Returns the parent group warehouse for the target warehouse in the Material Request."""
	if not material_request:
		return None

	target_wh = frappe.db.get_value("Material Request", material_request, "set_warehouse")
	if not target_wh:
		target_wh = frappe.db.get_value(
			"Material Request Item", {"parent": material_request}, "warehouse"
		)

	if target_wh:
		wh_data = frappe.db.get_value(
			"Warehouse", target_wh, ["is_group", "parent_warehouse"], as_dict=True
		)
		if wh_data:
			if wh_data.is_group:
				return target_wh
			elif wh_data.parent_warehouse:
				return wh_data.parent_warehouse

	return None


@frappe.whitelist()
def make_stock_in_entry(source_name, target_doc=None):
	"""Overrides ERPNext End Transit mapping for Stock Entries linked to an Internal Material Transfer.
	Ensures Source Warehouse is Transit and Target Warehouse uses the Target Warehouse specified
	in the Internal Material Transfer.
	"""
	from erpnext.stock.doctype.stock_entry.stock_entry import (
		make_stock_in_entry as erpnext_make_stock_in_entry,
	)

	doclist = erpnext_make_stock_in_entry(source_name, target_doc)

	imt = frappe.db.get_value(
		"Internal Material Transfer",
		{"stock_entry": source_name, "docstatus": 1},
		["name", "target_warehouse_group", "material_request", "company"],
		as_dict=True,
	)
	if not imt:
		return doclist

	transit_wh = None
	if doclist.get("items"):
		transit_wh = doclist.items[0].get("s_warehouse")
	if not transit_wh:
		transit_wh = frappe.db.get_value("Stock Entry", source_name, "to_warehouse")

	if transit_wh:
		doclist.from_warehouse = transit_wh

	target_whs = set()
	for row in doclist.get("items", []):
		if transit_wh:
			row.s_warehouse = transit_wh

		resolved_tgt = _resolve_end_transit_target_warehouse(
			target_wh=imt.target_warehouse_group,
			item_code=row.get("item_code"),
			company=imt.company,
			mr_warehouse=row.get("t_warehouse"),
			material_request=imt.material_request,
		)
		if resolved_tgt:
			row.t_warehouse = resolved_tgt
			target_whs.add(resolved_tgt)

	if len(target_whs) == 1:
		doclist.to_warehouse = next(iter(target_whs))
	elif len(target_whs) > 1:
		doclist.to_warehouse = None

	return doclist


def _resolve_end_transit_target_warehouse(
	target_wh, item_code=None, company=None, mr_warehouse=None, material_request=None
):
	"""Resolves a leaf Target Warehouse for End Transit based on Internal Material Transfer."""
	if not target_wh:
		return mr_warehouse

	wh_info = frappe.db.get_value("Warehouse", target_wh, ["is_group", "lft", "rgt"], as_dict=True)
	if not wh_info:
		return mr_warehouse

	# Case 1: IMT already selected a Leaf Warehouse directly
	if not wh_info.is_group:
		return target_wh

	# Case 2: IMT selected a Group Warehouse -> find leaf bins under it
	child_leaves = frappe.get_all(
		"Warehouse",
		filters={
			"lft": [">", wh_info.lft],
			"rgt": ["<", wh_info.rgt],
			"is_group": 0,
			"disabled": 0,
		},
		pluck="name",
		order_by="name asc",
	)

	if child_leaves:
		if mr_warehouse and mr_warehouse in child_leaves:
			return mr_warehouse

		if item_code:
			from warehouse_management_integration.api.item import (
				get_item_default_storage_warehouse,
			)

			default_bin = get_item_default_storage_warehouse(
				item_code=item_code,
				company=company,
				warehouse_group=target_wh,
			)
			if default_bin and default_bin in child_leaves:
				return default_bin

		return child_leaves[0]

	# Fallback when the group warehouse has no child leaf bins configured yet
	if mr_warehouse and not frappe.db.get_value("Warehouse", mr_warehouse, "is_group"):
		return mr_warehouse

	if material_request:
		mr_wh = frappe.db.get_value("Material Request", material_request, "set_warehouse")
		if not mr_wh:
			mr_wh = frappe.db.get_value(
				"Material Request Item", {"parent": material_request, "item_code": item_code}, "warehouse"
			)
		if mr_wh and not frappe.db.get_value("Warehouse", mr_wh, "is_group"):
			return mr_wh

	return None


@frappe.whitelist()
def get_source_leaf_bins(doctype, txt, searchfield, start, page_len, filters):
	"""Filter query for source_bin: returns leaf warehouses under source_warehouse_group
	along with Available Qty (Actual Qty - Reserved Stock) when item_code is provided.
	"""
	if isinstance(filters, str):
		filters = json.loads(filters)
	filters = filters or {}

	source_group = filters.get("source_warehouse_group")
	item_code = filters.get("item_code")
	limit_start = cint(start)
	limit_len = cint(page_len) or 20
	search_txt = f"%{txt or ''}%"

	conditions = ["w.is_group = 0", "w.disabled = 0", "(w.name LIKE %(txt)s OR w.warehouse_name LIKE %(txt)s)"]
	params = {
		"txt": search_txt,
		"start": limit_start,
		"page_len": limit_len,
	}

	if source_group:
		group_node = frappe.db.get_value("Warehouse", source_group, ["lft", "rgt"], as_dict=True)
		if not group_node:
			return []
		conditions.append("w.lft >= %(lft)s AND w.rgt <= %(rgt)s")
		params["lft"] = group_node.lft
		params["rgt"] = group_node.rgt

	from warehouse_management_integration.api.item import _get_permitted_leaf_warehouses

	permitted_rows = _get_permitted_leaf_warehouses(
		warehouse_group=source_group,
		reference_doctype="Internal Material Transfer",
	)
	permitted_names = [w["name"] for w in permitted_rows]
	if not permitted_names:
		return []
	conditions.append("w.name IN %(permitted_warehouses)s")
	params["permitted_warehouses"] = tuple(permitted_names)

	where_clause = " AND ".join(conditions)

	if item_code:
		params["item_code"] = item_code
		return frappe.db.sql(
			f"""
			SELECT w.name,
			       CONCAT(w.warehouse_name, ' (Avail: ',
			              ROUND(GREATEST(0, COALESCE(b.actual_qty, 0) - COALESCE(b.reserved_stock, 0)), 2), ')')
			FROM `tabWarehouse` w
			LEFT JOIN `tabBin` b ON b.warehouse = w.name AND b.item_code = %(item_code)s
			WHERE {where_clause}
			ORDER BY GREATEST(0, COALESCE(b.actual_qty, 0) - COALESCE(b.reserved_stock, 0)) DESC, w.name ASC
			LIMIT %(start)s, %(page_len)s
			""",
			params,
		)

	return frappe.db.sql(
		f"""
		SELECT w.name, w.warehouse_name
		FROM `tabWarehouse` w
		WHERE {where_clause}
		ORDER BY w.name ASC
		LIMIT %(start)s, %(page_len)s
		""",
		params,
	)
