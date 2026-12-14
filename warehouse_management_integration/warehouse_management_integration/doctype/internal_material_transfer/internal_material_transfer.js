// Copyright (c) 2026, Angel and contributors
// For license information, please see license.txt

frappe.ui.form.on("Internal Material Transfer", {
	setup: function (frm) {
		// Filter source_warehouse_group to only group warehouses
		frm.set_query("source_warehouse_group", function () {
			return {
				filters: {
					is_group: 1,
					disabled: 0,
					company: frm.doc.company || undefined,
				},
			};
		});

		// Filter target_warehouse_group to only group warehouses
		frm.set_query("target_warehouse_group", function () {
			return {
				filters: {
					is_group: 1,
					disabled: 0,
					company: frm.doc.company || undefined,
				},
			};
		});

		// Filter in_transit_warehouse to only Transit type warehouses
		frm.set_query("in_transit_warehouse", function () {
			return {
				filters: {
					warehouse_type: "Transit",
					is_group: 0,
					disabled: 0,
					company: frm.doc.company || undefined,
				},
			};
		});

		// Filter Customer to only Internal Customers
		frm.set_query("customer", function () {
			return {
				filters: {
					is_internal_customer: 1,
					disabled: 0,
				},
			};
		});

		// Filter Material Request: Purchase Purpose, Submitted, and not fully ordered/transferred
		frm.set_query("material_request", function () {
			return {
				filters: {
					material_request_type: "Purchase",
					docstatus: 1,
					status: ["not in", ["Ordered", "Transferred", "Received", "Stopped", "Cancelled"]],
					per_ordered: ["<", 100],
					company: frm.doc.company || undefined,
				},
			};
		});

		// Filter child table source_bin to leaf bins under source_warehouse_group
		frm.set_query("source_bin", "items", function (doc, cdt, cdn) {
			let row = locals[cdt] && locals[cdt][cdn];
			return {
				query:
					"warehouse_management_integration.warehouse_management_integration.doctype.internal_material_transfer.internal_material_transfer.get_source_leaf_bins",
				filters: {
					source_warehouse_group: doc.source_warehouse_group,
					item_code: row ? row.item_code : undefined,
				},
			};
		});
	},

	refresh: function (frm) {
		if (frm.doc.docstatus === 0) {
			frm.add_custom_button(
				__("Get Items from MR"),
				function () {
					fetch_items_from_mr(frm);
				},
				__("Actions")
			);
		}

		if (frm.doc.docstatus === 1 && frm.doc.sales_order) {
			frm.add_custom_button(
				__("View Sales Order"),
				function () {
					frappe.set_route("Form", "Sales Order", frm.doc.sales_order);
				}
			);
		}

		if (frm.doc.docstatus === 1 && !frm.doc.stock_entry) {
			frm.add_custom_button(
				__("Convert to Stock Entry"),
				function () {
					frappe.call({
						method:
							"warehouse_management_integration.warehouse_management_integration.doctype.internal_material_transfer.internal_material_transfer.convert_to_stock_entry",
						args: {
							internal_material_transfer: frm.doc.name,
						},
						freeze: true,
						freeze_message: __("Creating & submitting Stock Entry..."),
						callback: function (r) {
							if (r.message && r.message.stock_entry) {
								frappe.show_alert({
									message: __("Stock Entry {0} created and submitted successfully.", [
										r.message.stock_entry,
									]),
									indicator: "green",
								});
								frm.reload_doc();
							}
						},
					});
				}
			).addClass("btn-primary");
		}

		if (frm.doc.docstatus === 1 && frm.doc.stock_entry) {
			frm.add_custom_button(
				__("View Stock Entry"),
				function () {
					frappe.set_route("Form", "Stock Entry", frm.doc.stock_entry);
				}
			).addClass("btn-primary");
		}
	},

	material_request: function (frm) {
		if (!frm.doc.material_request) return;

		// Try auto-fetching target warehouse group if not set
		if (!frm.doc.target_warehouse_group) {
			frappe.call({
				method:
					"warehouse_management_integration.warehouse_management_integration.doctype.internal_material_transfer.internal_material_transfer.get_target_warehouse_group_from_mr",
				args: {
					material_request: frm.doc.material_request,
				},
				callback: function (r) {
					if (r.message) {
						frm.set_value("target_warehouse_group", r.message);
					}
				},
			});
		}

		if (frm.doc.source_warehouse_group) {
			fetch_items_from_mr(frm);
		} else {
			frappe.msgprint({
				title: __("Select Source Warehouse"),
				indicator: "orange",
				message: __(
					"Please select the <b>Source Warehouse (Group)</b> to calculate available stock in leaf bins."
				),
			});
		}
	},

	source_warehouse_group: function (frm) {
		if (frm.doc.material_request && frm.doc.source_warehouse_group) {
			if (frm.doc.items && frm.doc.items.length > 0) {
				frappe.confirm(
					__(
						"Source Warehouse Group changed. Do you want to recalculate leaf bin stock for the selected Material Request?"
					),
					function () {
						fetch_items_from_mr(frm);
					}
				);
			} else {
				fetch_items_from_mr(frm);
			}
		}
	},

	target_warehouse_group: function (frm) {
		if (frm.doc.items && frm.doc.items.length > 0) {
			frm.doc.items.forEach(function (row) {
				frappe.model.set_value(
					row.doctype,
					row.name,
					"target_warehouse_group",
					frm.doc.target_warehouse_group
				);
			});
		}
	},
});

frappe.ui.form.on("Internal Material Transfer Item", {
	transfer_qty: function (frm, cdt, cdn) {
		let row = locals[cdt][cdn];
		let req = flt(row.requested_qty);
		let xfer = flt(row.transfer_qty);
		let avail = flt(row.available_qty);

		row.difference_qty = xfer - req;

		if (xfer > avail) {
			frappe.msgprint({
				title: __("Insufficient Stock"),
				indicator: "red",
				message: __(
					"Transfer Qty (<b>{0}</b>) exceeds Available Qty (<b>{1}</b>) in bin <b>{2}</b>.",
					[xfer, avail, row.source_bin || "unassigned"]
				),
			});
		}

		frm.refresh_field("items");
	},

	source_bin: function (frm, cdt, cdn) {
		let row = locals[cdt][cdn];
		if (!row.source_bin || !row.item_code) return;

		// Fetch available stock (Actual Qty - Reserved Stock) in the newly selected bin
		frappe.db
			.get_value("Bin", { item_code: row.item_code, warehouse: row.source_bin }, [
				"actual_qty",
				"reserved_stock",
			])
			.then(function (r) {
				let actual = r && r.message ? flt(r.message.actual_qty) : 0;
				let reserved = r && r.message ? flt(r.message.reserved_stock) : 0;
				let avail = Math.max(0, actual - reserved);
				let req = flt(row.requested_qty);

				frappe.model.set_value(cdt, cdn, "available_qty", avail);

				let next_xfer = flt(row.transfer_qty);
				if (next_xfer > avail || (next_xfer === 0 && avail > 0 && req > 0)) {
					next_xfer = Math.min(avail, req > 0 ? req : avail);
				}
				frappe.model.set_value(cdt, cdn, "transfer_qty", next_xfer);
				frappe.model.set_value(cdt, cdn, "difference_qty", next_xfer - req);
			});
	},
});

function fetch_items_from_mr(frm) {
	if (!frm.doc.material_request) {
		frappe.msgprint(__("Please select a Material Request first."));
		return;
	}
	if (!frm.doc.source_warehouse_group) {
		frappe.msgprint(__("Please select a Source Warehouse Group first."));
		return;
	}

	frappe.call({
		method:
			"warehouse_management_integration.warehouse_management_integration.doctype.internal_material_transfer.internal_material_transfer.get_items_from_material_request",
		args: {
			material_request: frm.doc.material_request,
			source_warehouse_group: frm.doc.source_warehouse_group,
			target_warehouse_group: frm.doc.target_warehouse_group,
			current_doc: frm.doc.name,
		},
		freeze: true,
		freeze_message: __("Calculating bin allocations and stock availability..."),
		callback: function (r) {
			if (r.message) {
				frm.clear_table("items");
				r.message.forEach(function (d) {
					let row = frm.add_child("items");
					Object.assign(row, d);
				});
				frm.refresh_field("items");

				// Check if any items have shortfall
				let has_shortfall = r.message.some(function (d) {
					return flt(d.difference_qty) < 0;
				});

				if (has_shortfall) {
					frappe.show_alert(
						{
							message: __(
								"Stock allocated across bins. Note: Some items have insufficient stock (difference < 0)."
							),
							indicator: "orange",
						},
						7
					);
				} else {
					frappe.show_alert(
						{
							message: __("Items loaded and allocated to leaf bins successfully."),
							indicator: "green",
						},
						5
					);
				}
			}
		},
	});
}
