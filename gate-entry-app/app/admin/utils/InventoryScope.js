// app/admin/utils/InventoryScope.js - Scope fields for the two Blinkit
// Inventory Portal roles (26 Nov 2026), shared by Register and Assign Access.
// 10 Dec 2026: no Blinkit store anywhere. Everything is built on the warehouse master:
//
//   Bisleri Inventory Operator : one or more BIPL warehouses (at least one). One warehouse = it is
//                                fixed on the entry screen; several = the operator picks from them.
//                                Any operator of a warehouse can edit / withdraw its lines.
//   Blinkit Inventory Viewer   : nothing to choose - sees every warehouse's stock.
//
// value = { warehouses: [] }
import React from 'react';
import { View, Text } from 'react-native';
import { SearchMultiSelect } from '../../../components/ui/SearchSelect';

export const INV_OPERATOR = 'Bisleri Inventory Operator';
export const INV_VIEWER = 'Blinkit Inventory Viewer';
export const EMPTY_INV_SCOPE = { warehouses: [] };

export const needsInventoryScope = (roles) => roles.includes(INV_OPERATOR) || roles.includes(INV_VIEWER);

// Client-side check before saving; server repeats it (inventory_access.py).
export function inventoryScopeError(roles, v) {
  if (roles.includes(INV_OPERATOR) && !(v.warehouses || []).length) return 'Select at least one warehouse for this Bisleri Inventory Operator';
  return null;
}

export const inventoryScopeKey = (v) => [...(v.warehouses || [])].sort().join(',');

export default function InventoryScope({ roles, value, onChange, warehouses = [] }) {
  const operator = roles.includes(INV_OPERATOR);
  const viewer = roles.includes(INV_VIEWER);
  if (!operator && !viewer) return null;
  const whOptions = warehouses.map((w) => ({
    value: w.warehouse_code, label: w.warehouse_name ? `${w.warehouse_code} \u2014 ${w.warehouse_name}` : w.warehouse_code,
  }));
  const label = { fontSize: 12.5, fontWeight: '600', color: '#2B3A42', marginBottom: 6, marginTop: 4 };

  return (
    <View style={{ marginBottom: 16, zIndex: 5 }}>
      <Text style={{ fontSize: 12, fontWeight: '700', color: '#0F6B46', letterSpacing: 0.6, marginBottom: 8, textTransform: 'uppercase' }}>
        Blinkit Inventory Portal
      </Text>
      {operator && (
        <View style={{ marginBottom: 12, zIndex: 30 }}>
          <Text style={label}>BIPL warehouse(s) *</Text>
          <SearchMultiSelect
            name="BIPL warehouses" options={whOptions}
            selected={value.warehouses || []} onChange={(v) => onChange({ ...value, warehouses: v })}
            allLabel="Select warehouse(s)"
          />
          <Text style={{ fontSize: 11.5, color: '#8B99A3', marginTop: 4 }}>
            Normally one warehouse: it is fixed on the entry screen and the operator cannot choose another. With more than one, the operator picks from these only.
            Any operator of a warehouse can edit or withdraw its lines.
          </Text>
        </View>
      )}
      {viewer && (
        <View style={{ marginBottom: 12 }}>
          <Text style={{ fontSize: 12.5, color: '#2B3A42' }}>
            Nothing to choose: a Blinkit Inventory Viewer sees the stock of every warehouse (read-only).
          </Text>
        </View>
      )}
    </View>
  );
}
