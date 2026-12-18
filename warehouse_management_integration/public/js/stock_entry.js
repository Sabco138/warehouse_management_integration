// Copyright (c) 2026, Angel and contributors
// For license information, please see license.txt

const EWAYBILL_ADDRESS_FIELDS = [
	"bill_from_address",
	"bill_to_address",
	"ship_from_address",
	"ship_to_address",
];

function is_internal_material_transfer_entry(doc) {
	return Boolean(
		doc &&
			doc.purpose === "Material Transfer" &&
			!doc.is_return &&
			!doc.supplier &&
			!doc.subcontracting_order
	);
}

function apply_ewaybill_company_address_queries(frm) {
	EWAYBILL_ADDRESS_FIELDS.forEach(function (field) {
		if (!frm.fields_dict[field]) {
			return;
		}

		// Re-applied in onload/refresh so it takes precedence over india_compliance's setup() queries.
		frm.set_query(field, function (doc) {
			const active_doc = doc || frm.doc;

			if (!is_internal_material_transfer_entry(active_doc)) {
				if (field === "ship_from_address" || field === "ship_to_address") {
					return {
						filters: {
							country: "India",
							disabled: 0,
						},
					};
				}
				return;
			}

			if (!active_doc.company) {
				return {
					filters: {
						name: ["=", ""],
					},
				};
			}

			const filters = {
				link_doctype: "Company",
				link_name: active_doc.company,
				disabled: 0,
			};

			if (field === "ship_from_address" || field === "ship_to_address") {
				filters.country = "India";
			}

			return {
				query: "frappe.contacts.doctype.address.address.address_query",
				filters: filters,
			};
		});
	});
}

frappe.ui.form.on("Stock Entry", {
	setup: function (frm) {
		apply_ewaybill_company_address_queries(frm);
	},

	onload: function (frm) {
		apply_ewaybill_company_address_queries(frm);
	},

	refresh: function (frm) {
		apply_ewaybill_company_address_queries(frm);
	},

	purpose: function (frm) {
		apply_ewaybill_company_address_queries(frm);
	},

	stock_entry_type: function (frm) {
		apply_ewaybill_company_address_queries(frm);
	},

	is_return: function (frm) {
		apply_ewaybill_company_address_queries(frm);
	},

	company: function (frm) {
		apply_ewaybill_company_address_queries(frm);
	},

	supplier: function (frm) {
		apply_ewaybill_company_address_queries(frm);
	},

	subcontracting_order: function (frm) {
		apply_ewaybill_company_address_queries(frm);
	},
});
