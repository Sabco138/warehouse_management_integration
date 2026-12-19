// Copyright (c) 2026, Angel and contributors
// For license information, please see license.txt

function apply_item_warehouse_query(frm) {
	// Filter Accepted Warehouse based on the Item Master's Warehouse tab (Storage Locations).
	// Must run in setup/onload/refresh so it overrides ERPNext erpnext.queries.setup_queries().
	frm.set_query("warehouse", "items", function (doc, cdt, cdn) {
		let row = (locals[cdt] && locals[cdt][cdn]) || (cdt && cdn ? frappe.get_doc(cdt, cdn) : null);
		return {
			query: "warehouse_management_integration.api.item.get_item_warehouses_query",
			filters: {
				item_code: row ? row.item_code : "",
				company: (doc && doc.company) || frm.doc.company || undefined,
				set_warehouse: (doc && doc.set_warehouse) || frm.doc.set_warehouse || undefined,
				doctype: (doc && doc.doctype) || frm.doc.doctype || undefined,
			},
		};
	});
}

frappe.ui.form.on("Purchase Receipt", {
	setup: function (frm) {
		apply_item_warehouse_query(frm);
	},

	onload: function (frm) {
		apply_item_warehouse_query(frm);
	},

	refresh: function (frm) {
		apply_item_warehouse_query(frm);
		setup_recheck_menu(frm);
		auto_sync_recheck_items(frm);
		if (frm.fields_dict.custom_recheck_items?.grid) {
			frm.fields_dict.custom_recheck_items.grid.cannot_add_rows = true;
		}
	},
});

frappe.ui.form.on("Purchase Receipt Item", {
	item_code: function (frm, cdt, cdn) {
		let row = locals[cdt] && locals[cdt][cdn];
		if (!row || !row.item_code) return;

		// Preserve warehouse already mapped from Purchase Order unless blank
		if (row.purchase_order && row.warehouse) return;

		// Use frappe.after_ajax to ensure standard get_item_details has completed,
		// then apply the Item Master's configured Storage Location based on priority.
		frappe.after_ajax(function () {
			let current_row = locals[cdt] && locals[cdt][cdn];
			if (!current_row || !current_row.item_code) return;
			if (current_row.purchase_order && current_row.warehouse) return;

			frappe.call({
				method: "warehouse_management_integration.api.item.get_item_default_storage_warehouse",
				args: {
					item_code: current_row.item_code,
					company: frm.doc.company,
					set_warehouse: frm.doc.set_warehouse || undefined,
					reference_doctype: frm.doc.doctype || undefined,
				},
				callback: function (r) {
					if (r && r.message && current_row.warehouse !== r.message) {
						frappe.model.set_value(cdt, cdn, "warehouse", r.message);
					}
				},
			});
		});
	},
});

function setup_recheck_menu(frm) {
	if (frm.is_new() || frm.doc.docstatus !== 0) return;

	// Single direct Recheck button
	frm.add_custom_button(__("Recheck"), function () {
		send_selected_to_recheck(frm);
	});
}

function auto_sync_recheck_items(frm) {
	if (frm.is_new() || frm.doc.docstatus !== 0) return;
	if (frm.__wmi_synced_doc === frm.doc.name) return;

	let pr_items_count = (frm.doc.items || []).length;
	let recheck_items_count = (frm.doc.custom_recheck_items || []).length;

	// Fallback only for legacy PRs saved before validate hook populated custom_recheck_items
	if (pr_items_count > 0 && recheck_items_count === 0) {
		frm.__wmi_synced_doc = frm.doc.name;
		sync_recheck_table(frm, false, true);
	}
}

function sync_recheck_table(frm, show_alert, freeze_ui) {
	frappe.call({
		method: "warehouse_management_integration.api.recheck.sync_pr_recheck_items",
		args: { purchase_receipt: frm.doc.name },
		freeze: Boolean(show_alert || freeze_ui),
		freeze_message: __("Syncing Recheck items..."),
		callback: function (r) {
			if (r.message && r.message.success) {
				if (show_alert) {
					frappe.show_alert({
						message: __("Recheck items synchronized successfully."),
						indicator: "green",
					});
				}
				frm.reload_doc();
			}
		},
	});
}

function get_selected_rows(frm) {
	let grid = frm.fields_dict.custom_recheck_items?.grid;
	if (!grid) return [];

	// 1. Checked via checkbox (__checked)
	let checked_rows = grid.get_selected_children();
	if (checked_rows && checked_rows.length) {
		return checked_rows;
	}

	// 2. Check row names from grid.get_selected()
	let selected_names = grid.get_selected();
	if (selected_names && selected_names.length) {
		let matches = (frm.doc.custom_recheck_items || []).filter(r => selected_names.includes(r.name));
		if (matches.length) return matches;
	}

	return [];
}

function send_selected_to_recheck(frm) {
	let selected = get_selected_rows(frm);

	if (!selected.length) {
		frappe.msgprint({
			title: __("Select Item"),
			indicator: "orange",
			message: __(
				"Please select the item you want to recheck using the checkbox on the left of the table."
			),
		});
		return;
	}

	let targetItem = selected[0].item_code || selected[0].purchase_receipt_item;
	let targetName = selected[0].item_name || targetItem;

	let items_data = selected.map(function (row) {
		return {
			purchase_receipt_item: row.purchase_receipt_item,
			item_code: row.item_code,
			name: row.name,
			recheck_reason: row.recheck_reason || "Quantity Discrepancy",
		};
	});

	frappe.call({
		method: "warehouse_management_integration.api.recheck.mark_selected_for_recheck",
		args: {
			purchase_receipt: frm.doc.name,
			items_data: JSON.stringify(items_data),
		},
		freeze: true,
		freeze_message: __("Preparing {0} for recheck...", [targetName]),
		callback: function (r) {
			if (r.message && r.message.success) {
				frappe.show_alert({
					message: __("✓ {0} marked for Recheck in Putaway Scan.", [targetName]),
					indicator: "green",
				});
				frm.reload_doc();
			}
		},
	});
}
