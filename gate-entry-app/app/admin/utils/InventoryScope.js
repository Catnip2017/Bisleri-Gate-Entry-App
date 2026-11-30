// app/admin/utils/InventoryScope.js - Scope fields for the two Blinkit
// Inventory Portal roles (26 Nov 2026), shared by Register and Assign Access.
// 30 Nov 2026: the stores follow the Warehouse & Stores mapping, so:
//
//   Bisleri Inventory Operator : Warehouses (many). The Blinkit stores are the ones
//                                mapped to those warehouses (shown, not picked).
//   Blinkit Inventory Viewer   : Blinkit store (one, from the store master). Sees that
//                                store's stock from every warehouse mapped to it.
//
// value = { warehouses: [], store_code: '' }
import React, { useEffect, useState } from 'react';
import { View, Text } from 'react-native';
import { SearchMultiSelect, SearchSelect } from '../../../components/ui/SearchSelect';
import { inventoryAPI } from '../../../services/api';

export const INV_OPERATOR = 'Bisleri Inventory Operator';
export const INV_VIEWER = 'Blinkit Inventory Viewer';
export const EMPTY_INV_SCOPE = { warehouses: [], store_code: '' };


export const needsInventoryScope = (roles) => roles.includes(INV_OPERATOR) || roles.includes(INV_VIEWER);

// Client-side check before saving; server repeats it (inventory_access.py).
export function inventoryScopeError(roles, v) {
  if (!needsInventoryScope(roles)) return null;
  if (roles.includes(INV_OPERATOR) && !v.warehouses.length) return 'Select at least one warehouse for this Inventory Operator';
  if (roles.includes(INV_VIEWER) && !(v.store_code || '').trim()) return 'Select the Blinkit store for this Blinkit Inventory Viewer';
  return null;
}

export const inventoryScopeKey = (v) =>
  `${[...v.warehouses].sort().join(',')}|${(v.store_code || '').trim().toUpperCase()}`;

export default function InventoryScope({ roles, value, onChange, warehouses = [], selfUsername }) {
  const operator = roles.includes(INV_OPERATOR);
  const viewer = roles.includes(INV_VIEWER);
  const [stores, setStores] = useState(null);       // null = loading
  const [mapping, setMapping] = useState(null);     // { [warehouse_code]: [store_code] }
  const [storeErr, setStoreErr] = useState('');

  useEffect(() => {
    if (!viewer && !operator) return;
    Promise.all([inventoryAPI.getStores(), inventoryAPI.getMapping()])
      .then(([list, map]) => {
        setStores(list || []);
        const m = {};
        (map.warehouses || []).forEach((w) => { m[w.code] = w.stores || []; });
        setMapping(m);
        setStoreErr('');
      })
      .catch((e) => {
        setStores([]); setMapping({});
        setStoreErr(e?.response?.status === 503
          ? 'The Inventory Portal tables are not set up on this database yet.'
          : 'Could not load the Blinkit store list.');
      });
  }, [viewer, operator]);

  if (!operator && !viewer) return null;
  const whOptions = warehouses.map((w) => ({
    value: w.warehouse_code, label: w.warehouse_name ? `${w.warehouse_code} — ${w.warehouse_name}` : w.warehouse_code,
  }));
  const set = (k, v) => onChange({ ...value, [k]: v });
  const label = { fontSize: 12.5, fontWeight: '600', color: '#2B3A42', marginBottom: 6, marginTop: 4 };
  const hint = { fontSize: 11.5, color: '#8B99A3', marginTop: 4 };

  // What follows from the Warehouse & Stores mapping
  const opStores = operator && mapping
    ? [...new Set(value.warehouses.flatMap((w) => mapping[w] || []))].sort() : [];
  const opNoStores = operator && mapping ? value.warehouses.filter((w) => !(mapping[w] || []).length) : [];
  const viewerWh = viewer && mapping && value.store_code
    ? Object.keys(mapping).filter((w) => (mapping[w] || []).includes(value.store_code)).sort() : [];

  return (
    <View style={{ marginBottom: 16, zIndex: 5 }}>
      <Text style={{ fontSize: 12, fontWeight: '700', color: '#0F6B46', letterSpacing: 0.6, marginBottom: 8, textTransform: 'uppercase' }}>
        Blinkit Inventory Portal
      </Text>
      {viewer && (
        <View style={{ marginBottom: 12, zIndex: 30 }}>
          <Text style={label}>Blinkit store *</Text>
          <SearchSelect
            name="Blinkit store"
            options={(stores || []).map((st) => ({ value: st.code, label: st.label }))
              .concat(value.store_code && stores && !stores.some((st) => st.code === value.store_code)
                ? [{ value: value.store_code, label: value.store_code }] : [])}
            value={value.store_code || null}
            onChange={(v) => set('store_code', v)}
            placeholder={stores === null ? 'Loading stores…' : stores.length ? 'Select store' : 'No stores in the store master yet'}
            disabled={stores === null}
          />
          <Text style={{ fontSize: 11.5, color: storeErr ? '#C62828' : '#8B99A3', marginTop: 4 }}>
            {storeErr || 'The one Blinkit store this user sees (from the Blinkit store master).'}
          </Text>
          {value.store_code && mapping ? (
            <Text style={{ fontSize: 12, color: viewerWh.length ? '#0F6B46' : '#B45309', marginTop: 6 }}>
              {viewerWh.length
                ? `Sees stock from: ${viewerWh.join(', ')} (warehouses mapped to this store).`
                : 'No warehouse is mapped to this store yet — add it in Warehouse & Stores.'}
            </Text>
          ) : null}
        </View>
      )}
      {operator && (
        <View style={{ marginBottom: 12, zIndex: 20 }}>
          <Text style={label}>Warehouses *</Text>
          <SearchMultiSelect options={whOptions} selected={value.warehouses} onChange={(v) => set('warehouses', v)}
            allLabel={null} placeholder="Select warehouses" name="Inventory warehouses" />
          <Text style={{ fontSize: 11.5, color: storeErr ? '#C62828' : '#8B99A3', marginTop: 4 }}>
            {storeErr || 'The operator enters stock for these warehouses, for the Blinkit stores mapped to each of them.'}
          </Text>
          {value.warehouses.length > 0 && mapping ? (
            <>
              <Text style={{ fontSize: 12, color: opStores.length ? '#0F6B46' : '#B45309', marginTop: 6 }}>
                {opStores.length ? `Blinkit stores: ${opStores.join(', ')} (from the warehouse/store mapping).`
                  : 'No Blinkit stores are mapped to these warehouses yet — add them in Warehouse & Stores.'}
              </Text>
              {opNoStores.length > 0 && opStores.length > 0 ? (
                <Text style={{ fontSize: 12, color: '#B45309', marginTop: 2 }}>
                  No stores mapped yet for: {opNoStores.join(', ')}.
                </Text>
              ) : null}
            </>
          ) : null}
        </View>
      )}
    </View>
  );
}
