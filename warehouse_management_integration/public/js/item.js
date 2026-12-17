// Copyright (c) 2026, Angel and contributors
// For license information, please see license.txt

frappe.ui.form.on("Item", {
	setup: function (frm) {
		setup_storage_location_queries(frm);
	},
	refresh: function (frm) {
		setup_storage_location_queries(frm);
	},
	custom_has_multiple_components: function (frm) {
		frm.refresh_field("custom_components");
	},
});

frappe.ui.form.on("Item Storage Location", {
	custom_storage_locations_add: function (frm, cdt, cdn) {
		let row = locals[cdt][cdn];
		// Auto-assign next priority if not set
		let max_priority = 0;
		(frm.doc.custom_storage_locations || []).forEach((r) => {
			let p = cint(r.priority);
			if (r.name !== row.name && p > max_priority) {
				max_priority = p;
			}
		});
		frappe.model.set_value(cdt, cdn, "priority", max_priority + 1);
	},

	warehouse_group: function (frm, cdt, cdn) {
		let row = locals[cdt][cdn];
		if (row.default_storage_warehouse) {
			frappe.model.set_value(cdt, cdn, "default_storage_warehouse", "");
		}
	},
});

function setup_storage_location_queries(frm) {
	// Restrict warehouse_group to group warehouses (is_group = 1)
	frm.set_query("warehouse_group", "custom_storage_locations", function (doc, cdt, cdn) {
		let row = locals[cdt][cdn];
		return {
			filters: {
				is_group: 1,
				disabled: 0,
				company: (row && row.company) || undefined,
			},
		};
	});

	// Restrict default_storage_warehouse to leaf bins under that row's warehouse_group
	frm.set_query("default_storage_warehouse", "custom_storage_locations", function (doc, cdt, cdn) {
		let row = locals[cdt][cdn];
		let group = row ? row.warehouse_group : null;
		if (group) {
			return {
				query: "warehouse_management_integration.api.item.get_storage_warehouses_query",
				filters: {
					warehouse_group: group,
				},
			};
		} else {
			return {
				filters: {
					is_group: 0,
					disabled: 0,
				},
			};
		}
	});
}
