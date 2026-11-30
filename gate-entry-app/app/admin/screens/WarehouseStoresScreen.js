// app/admin/screens/WarehouseStoresScreen.js
// "Warehouse & Stores" tab in User Management (30 Nov 2026, IT Admin only).
// Which BIPL warehouse serves which Blinkit store — many-to-many. This mapping
// decides what a Bisleri Inventory Operator can enter (his warehouses -> the
// stores mapped to them) and what a Blinkit viewer sees (his store -> the
// warehouses mapped to it). The client's Excel is loaded with
// scripts/load_inventory_masters.py --mapping; this screen is for changes after that.
import React, { useState, useEffect, useMemo, useCallback } from 'react';
import { View, Text, ScrollView, TextInput, ActivityIndicator, TouchableOpacity } from 'react-native';
import { inventoryAPI, handleAPIError } from '../../../services/api';
import { showAlert } from '../../../utils/customModal';
import AppButton from '../../../components/ui/AppButton';
import { SearchMultiSelect, SearchSelect } from '../../../components/ui/SearchSelect';
import { green } from '../../../utils/theme';

const card = {
  backgroundColor: '#fff', borderRadius: 12, borderWidth: 1, borderColor: '#C5E0D6', padding: 14, marginBottom: 14,
};
const sameList = (a, b) => a.length === b.length && [...a].sort().every((v, i) => v === [...b].sort()[i]);

export default function WarehouseStoresScreen() {
  const [data, setData] = useState(null);          // { warehouses: [{code,name,stores}], stores: [{code,name,label}] }
  const [error, setError] = useState('');
  const [selected, setSelected] = useState(null);  // warehouse code being edited
  const [draft, setDraft] = useState([]);          // store codes for that warehouse
  const [saving, setSaving] = useState(false);
  const [filter, setFilter] = useState('');
  const [onlyEmpty, setOnlyEmpty] = useState(false);

  const load = useCallback(async () => {
    try {
      const d = await inventoryAPI.getMapping();
      setData(d); setError('');
      return d;
    } catch (e) {
      setError(e?.response?.status === 503
        ? 'The Inventory Portal tables are not set up on this database yet (run "alembic upgrade head" on the backend).'
        : handleAPIError(e));
      setData({ warehouses: [], stores: [] });
      return null;
    }
  }, []);
  useEffect(() => { load(); }, [load]);

  const byCode = useMemo(() => {
    const m = {};
    (data?.warehouses || []).forEach((w) => { m[w.code] = w; });
    return m;
  }, [data]);
  const whOptions = (data?.warehouses || []).map((w) => ({
    value: w.code, label: `${w.code}${w.name ? ` — ${w.name}` : ''}${w.stores.length ? '' : '  (no stores)'}`,
  }));
  const storeOptions = (data?.stores || []).map((s) => ({ value: s.code, label: s.label }));
  const current = selected ? (byCode[selected]?.stores || []) : [];
  const dirty = selected && !sameList(current, draft);

  const pick = (code) => {
    setSelected(code);
    setDraft(code ? [...(byCode[code]?.stores || [])] : []);
  };

  const save = async () => {
    setSaving(true);
    try {
      await inventoryAPI.setMapping(selected, draft);
      await load();
      showAlert('Saved', `${selected} now serves ${draft.length} Blinkit store${draft.length === 1 ? '' : 's'}.`);
    } catch (e) {
      showAlert('Could not save', handleAPIError(e));
    } finally {
      setSaving(false);
    }
  };

  if (!data) {
    return <View style={{ padding: 40, alignItems: 'center' }}><ActivityIndicator size="large" color="#0F6B46" /></View>;
  }

  const rows = (data.warehouses || []).filter((w) => {
    if (onlyEmpty && w.stores.length) return false;
    const q = filter.trim().toLowerCase();
    return !q || `${w.code} ${w.name} ${w.stores.join(' ')}`.toLowerCase().includes(q);
  });
  const emptyCount = (data.warehouses || []).filter((w) => !w.stores.length).length;
  const pairCount = (data.warehouses || []).reduce((n, w) => n + w.stores.length, 0);

  return (
    <ScrollView style={{ flex: 1, backgroundColor: green.tint1 }} contentContainerStyle={{ padding: 14, paddingBottom: 40 }}>
      <View style={{ maxWidth: 1000, width: '100%', alignSelf: 'center' }}>
        <Text style={{ fontSize: 18, fontWeight: '700', color: '#00604F' }}>Warehouse & Stores</Text>
        <Text style={{ fontSize: 13, color: '#5F6B73', marginTop: 4, marginBottom: 14 }}>
          Which BIPL warehouse serves which Blinkit store. An operator can enter stock only for his warehouses and the
          stores mapped to them; a Blinkit viewer sees his store from every warehouse mapped to it.
        </Text>

        {error ? (
          <View style={[card, { backgroundColor: '#FFF8E6', borderColor: '#F3D58A' }]}>
            <Text style={{ color: '#7A5A00', fontSize: 13.5 }}>{error}</Text>
          </View>
        ) : null}

        {/* Edit one warehouse */}
        <View style={[card, { zIndex: 20 }]}>
          <Text style={{ fontSize: 15, fontWeight: '700', color: '#1B2A32', marginBottom: 10 }}>Edit a warehouse</Text>
          <View style={{ zIndex: 30, marginBottom: 12 }}>
            <Text style={{ fontSize: 12.5, fontWeight: '600', color: '#2B3A42', marginBottom: 6 }}>BIPL warehouse</Text>
            <SearchSelect name="BIPL warehouse" options={whOptions} value={selected} onChange={pick}
              placeholder={whOptions.length ? 'Select warehouse' : 'No warehouses found'} />
          </View>
          {selected ? (
            <View style={{ zIndex: 20 }}>
              <Text style={{ fontSize: 12.5, fontWeight: '600', color: '#2B3A42', marginBottom: 6 }}>Blinkit stores it serves</Text>
              <SearchMultiSelect name="Blinkit stores" options={storeOptions} selected={draft} onChange={setDraft}
                allLabel={null} placeholder={storeOptions.length ? 'Select Blinkit stores' : 'No stores in the store master yet'} />
              <Text style={{ fontSize: 11.5, color: '#8B99A3', marginTop: 4 }}>
                Saving replaces this warehouse's list. Stock already entered is never changed.
              </Text>
              <View style={{ flexDirection: 'row', gap: 10, marginTop: 12 }}>
                <AppButton title="Save" icon="check" onPress={save} loading={saving} disabled={!dirty} />
                <AppButton title="Cancel" variant="secondary" onPress={() => pick(null)} disabled={saving} />
              </View>
            </View>
          ) : null}
        </View>

        {/* Overview */}
        <View style={card}>
          <Text style={{ fontSize: 15, fontWeight: '700', color: '#1B2A32' }}>All warehouses</Text>
          <Text style={{ fontSize: 12.5, color: '#5F6B73', marginTop: 2, marginBottom: 10 }}>
            {pairCount} pair{pairCount === 1 ? '' : 's'} mapped · {emptyCount} warehouse{emptyCount === 1 ? '' : 's'} with no stores yet
          </Text>
          <View style={{ flexDirection: 'row', gap: 10, flexWrap: 'wrap', marginBottom: 10 }}>
            <TextInput
              style={{ flex: 1, minWidth: 200, borderWidth: 1, borderColor: '#C5E0D6', borderRadius: 8, paddingHorizontal: 12, minHeight: 40, fontSize: 14 }}
              placeholder="Search warehouse or store"
              value={filter} onChangeText={setFilter} accessibilityLabel="Search warehouse or store"
            />
            <AppButton title={onlyEmpty ? 'Showing: no stores yet' : 'Show only warehouses with no stores'}
              variant="secondary" onPress={() => setOnlyEmpty((v) => !v)} />
          </View>
          {rows.length === 0 ? (
            <Text style={{ color: '#5F6B73', fontSize: 13.5, paddingVertical: 12 }}>Nothing matches.</Text>
          ) : rows.map((w) => (
            <TouchableOpacity key={w.code} onPress={() => pick(w.code)} accessibilityRole="button"
              accessibilityLabel={`Edit ${w.code}`}
              style={{ flexDirection: 'row', gap: 12, paddingVertical: 10, borderTopWidth: 1, borderTopColor: '#E6F1EC',
                backgroundColor: selected === w.code ? '#F1F8F4' : 'transparent' }}>
              <View style={{ width: 220 }}>
                <Text style={{ fontSize: 13.5, fontWeight: '700', color: '#1B2A32' }}>{w.code}</Text>
                {w.name ? <Text style={{ fontSize: 12, color: '#5F6B73' }}>{w.name}</Text> : null}
              </View>
              <Text style={{ flex: 1, fontSize: 13, color: w.stores.length ? '#1B2A32' : '#B45309' }}>
                {w.stores.length ? w.stores.join(', ') : 'No stores mapped yet'}
              </Text>
            </TouchableOpacity>
          ))}
        </View>
      </View>
    </ScrollView>
  );
}
