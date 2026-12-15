// app/inventory/InventoryPortal.js - Blinkit Inventory Portal (26 Nov 2026).
//
// One screen inside AppShell; its pages show as the sidebar sub-menu on
// desktop web and as tab buttons on phones / narrow windows:
//
//   Bisleri Inventory Operator : Inventory View (today, with today's numbers on top) · Inventory Entry · Inventory History
//   Blinkit Inventory Viewer   : Inventory View · Inventory History
//   IT Admin (Admin Hub tile)  : a switch at the top - 'Bisleri Operator' layout (all four pages) or
//                                'Blinkit Viewer' layout (View + History).
//                                All data is shown; Entry can be tried but nothing is saved.
//
// All scope rules live on the server (/inventory/*): the screen only shows
// what the API returns. Rules mirrored here for instant feedback (10 Dec 2026): date is always
// today, whole Cases/Jars >= 1, the operator's own warehouse (one = fixed label, several = pick),
// SKU from item_master. There is no Blinkit store on any screen. Saved lines can be edited /
// withdrawn by any operator of the same warehouse (reason required, every change kept in the line's
// history). A SKU added again the same day is a new line: a pop-up shows the saved quantity and the
// new total first, and the quantities add up. Blinkit sees one summed row per warehouse + SKU + date.
import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  View, Text, TextInput, TouchableOpacity, ScrollView, ActivityIndicator, Platform, Modal,
  useWindowDimensions,
} from 'react-native';
import { useRouter } from 'expo-router';
import { MaterialIcons } from '@expo/vector-icons';
import AppShell from '../../components/ui/AppShell';
import { WIDE_BREAKPOINT } from '../../components/ui/AppHeader';
import DateField from '../../components/ui/DateField';
import { SearchMultiSelect, SearchSelect } from '../../components/ui/SearchSelect';
import { inventoryAPI, handleAPIError } from '../../services/api';
import { getCurrentUser } from '../../utils/jwtUtils';
import { showAlert, confirmAction } from '../../utils/customModal';

// ── helpers ──────────────────────────────────────────────────────────────────
const isoOf = (d) => (d ? `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}` : null);
const dateOf = (iso) => (iso ? new Date(`${iso}T00:00:00`) : null);
const ddmmyyyy = (iso) => (iso ? `${iso.slice(8, 10)}/${iso.slice(5, 7)}/${iso.slice(0, 4)}` : '—');
const addDays = (iso, n) => { const d = dateOf(iso); d.setDate(d.getDate() + n); return isoOf(d); };
const daysBetween = (a, b) => Math.round((dateOf(b) - dateOf(a)) / 86400000) + 1;
const stamp = (raw) => {
  if (!raw) return '—';
  const d = new Date(/(Z|[+-]\d\d:?\d\d)$/.test(raw) ? raw : `${raw}Z`);
  if (isNaN(d.getTime())) return '—';
  return `${d.toLocaleDateString('en-GB')} ${d.toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit' })}`;
};
const errDetail = (e) => {
  const d = e?.response?.data?.detail;
  if (d && typeof d === 'object') return d;
  return { message: handleAPIError(e) };
};
const saveBlob = (blob, name) => {
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url; a.download = name; a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
};

const C = {
  bg: '#EEF5F2', card: '#fff', border: '#E0E9E5', text: '#12202A', sub: '#5B6B75', muted: '#8B99A3',
  green: '#0F6B46', teal: '#00836F', deep: '#00604F', red: '#C62828', soft: '#E6F1EC',
};
const card = {
  backgroundColor: C.card, borderRadius: 14, borderWidth: 1, borderColor: C.border, padding: 18,
  ...(Platform.OS === 'web' ? { boxShadow: '0px 4px 14px rgba(0,96,79,0.06)' } : {}),
};

function Btn({ label, icon, onPress, kind = 'primary', disabled, busy, small, testID }) {
  const primary = kind === 'primary';
  const danger = kind === 'danger';
  return (
    <TouchableOpacity
      onPress={onPress} disabled={disabled || busy} testID={testID}
      accessibilityRole="button" accessibilityLabel={label}
      style={{
        flexDirection: 'row', alignItems: 'center', justifyContent: 'center', gap: 6,
        minHeight: small ? 36 : 44, paddingHorizontal: small ? 12 : 18, borderRadius: 10,
        backgroundColor: primary ? (disabled ? '#9CB5AA' : C.green) : '#fff',
        borderWidth: primary ? 0 : 1.5, borderColor: danger ? '#E7A6A6' : C.green,
        opacity: disabled && !primary ? 0.5 : 1,
        ...(Platform.OS === 'web' ? { cursor: disabled ? 'default' : 'pointer' } : {}),
      }}
    >
      {busy ? <ActivityIndicator size="small" color={primary ? '#fff' : C.green} /> : (
        icon ? <MaterialIcons name={icon} size={small ? 16 : 18} color={primary ? '#fff' : danger ? C.red : C.green} /> : null
      )}
      <Text style={{ color: primary ? '#fff' : danger ? C.red : C.green, fontWeight: '700', fontSize: small ? 13 : 14 }}>{label}</Text>
    </TouchableOpacity>
  );
}

function Field({ title, children, flex = 1, minWidth = 180, z }) {
  return (
    <View style={{ flex, minWidth, zIndex: z || 1 }}>
      {title ? <Text style={{ fontSize: 13, fontWeight: '600', color: C.text, marginBottom: 6 }}>{title}</Text> : null}
      {children}
    </View>
  );
}

const inputStyle = (err) => ({
  borderWidth: 1.5, borderColor: err ? C.red : '#CFDDD7', borderRadius: 10, paddingHorizontal: 12,
  minHeight: 44, fontSize: 14, color: C.text, backgroundColor: '#fff',
});

function Stat({ label, value, icon }) {
  return (
    <View style={{
      flex: 1, minWidth: 170, borderRadius: 14, padding: 16, backgroundColor: C.teal,
      ...(Platform.OS === 'web' ? { backgroundImage: 'linear-gradient(135deg, #00A68B 0%, #00836F 60%, #00604F 100%)' } : {}),
    }}>
      <View style={{ flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between' }}>
        <Text style={{ color: 'rgba(255,255,255,0.85)', fontSize: 13, fontWeight: '600' }}>{label}</Text>
        <View style={{ width: 32, height: 32, borderRadius: 9, backgroundColor: 'rgba(255,255,255,0.18)', alignItems: 'center', justifyContent: 'center' }}>
          <MaterialIcons name={icon} size={18} color="#fff" />
        </View>
      </View>
      <Text style={{ color: '#fff', fontSize: 28, fontWeight: '800', marginTop: 6 }}>{value}</Text>
    </View>
  );
}

// ── SKU picker: type to search item_master (server, debounced) ───────────────
function SkuPicker({ value, onChange, error }) {
  const [q, setQ] = useState('');
  const [open, setOpen] = useState(false);
  const [rows, setRows] = useState([]);
  const [loading, setLoading] = useState(false);
  const timer = useRef(null);
  const box = useRef(null);
  // Clicking anywhere else on the page closes the list (web)
  useEffect(() => {
    if (!open || Platform.OS !== 'web' || typeof document === 'undefined') return undefined;
    const away = (e) => { const el = box.current; if (el && el.contains && !el.contains(e.target)) setOpen(false); };
    document.addEventListener('mousedown', away);
    document.addEventListener('touchstart', away);
    return () => { document.removeEventListener('mousedown', away); document.removeEventListener('touchstart', away); };
  }, [open]);
  useEffect(() => {
    if (!open) return undefined;
    clearTimeout(timer.current);
    timer.current = setTimeout(async () => {
      setLoading(true);
      try { setRows(await inventoryAPI.searchSkus(q.trim())); } catch (e) { setRows([]); }
      setLoading(false);
    }, 250);
    return () => clearTimeout(timer.current);
  }, [q, open]);
  return (
    <View ref={box} style={{ zIndex: open ? 70 : 1 }}>
      <TouchableOpacity
        onPress={() => { setOpen((o) => !o); setQ(''); }}
        accessibilityRole="button" accessibilityLabel={`SKU: ${value ? value.name : 'Select SKU'}`}
        style={[inputStyle(error), { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between' },
          value && !error && { borderColor: C.green }, Platform.OS === 'web' ? { cursor: 'pointer' } : null]}
      >
        <Text style={{ flex: 1, fontSize: 13.5, color: value ? C.text : C.muted }} numberOfLines={1}>
          {value ? value.name : 'Search SKU name'}
        </Text>
        <MaterialIcons name="search" size={18} color={C.muted} />
      </TouchableOpacity>
      {open && (
        <View style={{
          position: 'absolute', top: '100%', left: 0, right: 0, marginTop: 4, backgroundColor: '#fff',
          borderWidth: 1, borderColor: C.border, borderRadius: 10, paddingTop: 6, zIndex: 100, minWidth: 280,
          ...(Platform.OS === 'web' ? { boxShadow: '0px 6px 18px rgba(0,0,0,0.12)' } : { elevation: 8 }),
        }}>
          <TextInput
            value={q} onChangeText={setQ} autoFocus placeholder="Type SKU name…" placeholderTextColor={C.muted}
            style={{ marginHorizontal: 8, marginBottom: 4, borderWidth: 1, borderColor: '#CFDDD7', borderRadius: 8, paddingHorizontal: 10, paddingVertical: 7, fontSize: 13 }}
          />
          <ScrollView style={{ maxHeight: 260 }} nestedScrollEnabled keyboardShouldPersistTaps="handled">
            {loading && <ActivityIndicator style={{ margin: 10 }} color={C.green} />}
            {!loading && rows.map((r) => (
              <TouchableOpacity key={r.code} onPress={() => { onChange(value?.code === r.code ? null : r); setOpen(false); }}
                accessibilityRole="button" accessibilityLabel={r.name}
                style={{ paddingHorizontal: 12, paddingVertical: 9, backgroundColor: value?.code === r.code ? '#EAF5F0' : '#fff' }}>
                <Text style={{ fontSize: 13, color: C.text, fontWeight: '600' }}>{r.name}</Text>
              </TouchableOpacity>
            ))}
            {!loading && rows.length === 0 && <Text style={{ padding: 12, fontSize: 12.5, color: C.muted }}>No SKUs found</Text>}
          </ScrollView>
        </View>
      )}
    </View>
  );
}

// ── Dialogs: edit a line, duplicate warning, history, withdraw (30 Nov 2026) ──
const failMsg = (message) => ({ response: { data: { detail: { message } } } });

function Overlay({ title, onClose, children, footer, width = 680 }) {
  return (
    <Modal transparent animationType="fade" visible onRequestClose={onClose}>
      <View style={{ flex: 1, backgroundColor: 'rgba(10,25,20,0.45)', alignItems: 'center', justifyContent: 'center', padding: 16 }}>
        <View style={{ width: '100%', maxWidth: width, maxHeight: '92%', backgroundColor: '#fff', borderRadius: 16, padding: 18 }}>
          <View style={{ flexDirection: 'row', alignItems: 'center', marginBottom: 10 }}>
            <Text style={{ flex: 1, fontSize: 17, fontWeight: '800', color: C.text }}>{title}</Text>
            <TouchableOpacity onPress={onClose} accessibilityRole="button" accessibilityLabel="Close" style={{ padding: 4 }}>
              <MaterialIcons name="close" size={22} color={C.sub} />
            </TouchableOpacity>
          </View>
          <ScrollView style={{ flexShrink: 1 }} contentContainerStyle={{ paddingBottom: 6 }} keyboardShouldPersistTaps="handled">
            {children}
          </ScrollView>
          {footer ? (
            <View style={{ flexDirection: 'row', justifyContent: 'flex-end', gap: 10, flexWrap: 'wrap', marginTop: 12 }}>{footer}</View>
          ) : null}
        </View>
      </View>
    </Modal>
  );
}

function Check({ on, onPress, label, sub }) {
  return (
    <TouchableOpacity
      onPress={onPress} accessibilityRole="checkbox" accessibilityState={{ checked: on }} accessibilityLabel={label}
      style={{ flexDirection: 'row', alignItems: 'flex-start', gap: 8, ...(Platform.OS === 'web' ? { cursor: 'pointer' } : {}) }}
    >
      <MaterialIcons name={on ? 'check-box' : 'check-box-outline-blank'} size={22} color={on ? C.green : C.muted} />
      <View style={{ flex: 1 }}>
        <Text style={{ fontSize: 13, color: C.text, fontWeight: '600' }}>{label}</Text>
        {sub}
      </View>
    </TouchableOpacity>
  );
}

// Warehouse: one warehouse -> a fixed label (nothing to pick); several -> a picker of the user's own list.
function WarehouseField({ options, value, onChange, error, z }) {
  if (options.length <= 1) {
    const o = options[0];
    return (
      <Field title="BIPL warehouse" z={z} minWidth={220}>
        <View style={[inputStyle(false), { justifyContent: 'center', backgroundColor: '#F4F7F6' }]}>
          <Text style={{ fontSize: 14, color: C.text, fontWeight: '600' }} numberOfLines={1}>{o ? o.label : 'No warehouse assigned'}</Text>
        </View>
        {error ? <Text style={{ color: C.red, fontSize: 12 }}>{error}</Text> : null}
      </Field>
    );
  }
  return (
    <Field title="BIPL warehouse *" z={z} minWidth={220}>
      <SearchSelect name="BIPL warehouse" options={options} value={value} onChange={onChange} placeholder="Select warehouse" error={error} />
      {error ? <Text style={{ color: C.red, fontSize: 12 }}>{error}</Text> : null}
    </Field>
  );
}

// Date: always today (server enforced), shown as read-only text.
function TodayField({ date }) {
  return (
    <Field title="Date" minWidth={160} flex={0.8}>
      <View style={[inputStyle(false), { justifyContent: 'center', backgroundColor: '#F4F7F6' }]}>
        <Text style={{ fontSize: 14, color: C.text, fontWeight: '600' }}>{ddmmyyyy(date)}</Text>
      </View>
    </Field>
  );
}

// One editor for both an unsaved line (no reason) and a saved line (reason required).
function LineForm({ initial, lookups, saved, onSubmit, onCancel, submitLabel }) {
  const fmtWh = (w) => ({ value: w.code, label: w.name ? `${w.code} — ${w.name}` : w.code });
  const [f, setF] = useState({
    inv_date: initial.inv_date, warehouse_code: initial.warehouse_code,
    sku: initial.sku_code ? { code: initial.sku_code, name: initial.sku_name || '' } : null,
    quantity: String(initial.quantity ?? ''), batch_no: initial.batch_no || '', mfg_date: initial.mfg_date || null,
  });
  const [reason, setReason] = useState('');
  const [fErr, setFErr] = useState({});
  const [msg, setMsg] = useState('');
  const [busy, setBusy] = useState(false);
  const set = (k, v) => { setF((x) => ({ ...x, [k]: v })); setFErr((e) => ({ ...e, [k]: null })); setMsg(''); };
  const withCurrent = (opts, code) => (code && !opts.some((o) => o.value === code) ? [...opts, { value: code, label: code }] : opts);
  const whOptions = withCurrent(lookups.warehouses.map(fmtWh), f.warehouse_code);

  const validate = () => {
    const e = {};
    if (!f.warehouse_code) e.warehouse_code = 'Pick a warehouse';
    if (!f.sku) e.sku = 'Pick a SKU';
    if (!/^\d+$/.test(String(f.quantity)) || Number(f.quantity) < 1) e.quantity = 'Whole number, 1 or more';
    if (f.mfg_date && f.inv_date && f.mfg_date > f.inv_date) e.mfg_date = 'Must not be after the date';
    if (saved && reason.trim().length < 3) e.reason = 'Please give a reason (at least 3 characters)';
    setFErr(e);
    return Object.keys(e).length === 0;
  };
  const go = async () => {
    if (!validate()) return;
    setBusy(true); setMsg('');
    try {
      await onSubmit({
        inv_date: f.inv_date, warehouse_code: f.warehouse_code,
        sku_code: f.sku.code, sku_name: f.sku.name, quantity: Number(f.quantity),
        batch_no: f.batch_no.trim() || null, mfg_date: f.mfg_date || null,
      }, reason.trim());
    } catch (e) {
      setMsg(errDetail(e).message || 'Could not save');
      setBusy(false);
    }
  };
  const err = (k) => (fErr[k] ? <Text style={{ color: C.red, fontSize: 12 }}>{fErr[k]}</Text> : null);
  return (
    <Overlay
      title={saved ? 'Edit saved line' : 'Edit line'} onClose={onCancel}
      footer={(
        <>
          <Btn label="Cancel" kind="outline" onPress={onCancel} disabled={busy} small />
          <Btn label={submitLabel || 'Save'} icon="check" onPress={go} busy={busy} small testID="inv-edit-save" />
        </>
      )}
    >
      {saved ? (
        <Text style={{ fontSize: 12.5, color: C.sub, marginBottom: 10 }}>
          The old and the new value are kept in the line's history together with your reason. The date of a saved line cannot be changed.
        </Text>
      ) : null}
      <View style={{ flexDirection: 'row', flexWrap: 'wrap', gap: 12, zIndex: 30 }}>
        <TodayField date={f.inv_date} />
        <WarehouseField options={whOptions} value={f.warehouse_code} z={40}
          onChange={(v) => set('warehouse_code', v)} error={fErr.warehouse_code} />
      </View>
      <View style={{ flexDirection: 'row', flexWrap: 'wrap', gap: 12, marginTop: 12, zIndex: 20 }}>
        <Field title="SKU *" flex={2} minWidth={260} z={38}>
          <SkuPicker value={f.sku} onChange={(r) => set('sku', r)} error={fErr.sku} />
          {err('sku')}
        </Field>
        <Field title="Cases/Jars *" minWidth={110} flex={0.5}>
          <TextInput value={String(f.quantity)} onChangeText={(v) => set('quantity', v.replace(/[^0-9]/g, ''))} keyboardType="number-pad"
            style={inputStyle(fErr.quantity)} accessibilityLabel="Quantity (cases/jars)" />
          {err('quantity')}
        </Field>
      </View>
      <View style={{ flexDirection: 'row', flexWrap: 'wrap', gap: 12, marginTop: 12, zIndex: 10 }}>
        <Field title="Batch (optional)" minWidth={180}>
          <TextInput value={f.batch_no} onChangeText={(v) => set('batch_no', v)} maxLength={100} style={inputStyle(false)} accessibilityLabel="Batch" />
        </Field>
        <Field title="Mfg. date (optional)" minWidth={170}>
          <DateField value={dateOf(f.mfg_date)} maxDate={dateOf(f.inv_date)} onChange={(d) => set('mfg_date', isoOf(d))} placeholder="Optional" />
          {err('mfg_date')}
        </Field>
      </View>
      {saved ? (
        <View style={{ marginTop: 12 }}>
          <Text style={{ fontSize: 13, fontWeight: '600', color: C.text, marginBottom: 6 }}>Reason for the change *</Text>
          <TextInput value={reason} onChangeText={(v) => { setReason(v); setFErr((x) => ({ ...x, reason: null })); }} maxLength={500} multiline
            placeholder="e.g. Wrong count entered" placeholderTextColor={C.muted}
            style={[inputStyle(fErr.reason), { minHeight: 64, textAlignVertical: 'top', paddingTop: 10 }]} accessibilityLabel="Reason" />
          {err('reason')}
        </View>
      ) : null}
      {msg ? <Text style={{ color: C.red, fontSize: 13, marginTop: 10 }}>{msg}</Text> : null}
    </Overlay>
  );
}

function EditSavedDialog({ row, lookups, onClose, onSaved }) {
  const initial = {
    inv_date: row.inv_date, warehouse_code: row.warehouse_code,
    sku_code: row.sku_code, sku_name: row.sku_name, quantity: row.quantity, batch_no: row.batch_no, mfg_date: row.mfg_date,
  };
  const submit = async (v, reason) => {
    const body = { reason };
    ['warehouse_code', 'sku_code', 'quantity'].forEach((k) => { if (String(v[k]) !== String(initial[k])) body[k] = v[k]; });
    if ((v.batch_no || '') !== (initial.batch_no || '')) body.batch_no = v.batch_no || '';
    if ((v.mfg_date || '') !== (initial.mfg_date || '')) body.mfg_date = v.mfg_date || '';
    if (Object.keys(body).length === 1) throw failMsg('Nothing was changed');
    await inventoryAPI.editEntry(row.id, body);
    onSaved('Line updated. The change is recorded in its history.');
  };
  return <LineForm initial={initial} lookups={lookups} saved onSubmit={submit} onCancel={onClose} />;
}

function ReasonDialog({ title, text, confirmText, onConfirm, onClose }) {
  const [reason, setReason] = useState('');
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState('');
  const go = async () => {
    if (reason.trim().length < 3) { setMsg('Please give a reason (at least 3 characters)'); return; }
    setBusy(true); setMsg('');
    try { await onConfirm(reason.trim()); } catch (e) { setMsg(errDetail(e).message || 'Could not save'); setBusy(false); }
  };
  return (
    <Overlay title={title} onClose={onClose} width={520}
      footer={(<><Btn label="Cancel" kind="outline" onPress={onClose} disabled={busy} small /><Btn label={confirmText} kind="primary" icon="delete-outline" onPress={go} busy={busy} small testID="inv-reason-ok" /></>)}>
      <Text style={{ fontSize: 13.5, color: C.text, marginBottom: 10 }}>{text}</Text>
      <TextInput value={reason} onChangeText={(v) => { setReason(v); setMsg(''); }} maxLength={500} multiline autoFocus
        placeholder="Reason *" placeholderTextColor={C.muted}
        style={[inputStyle(!!msg), { minHeight: 64, textAlignVertical: 'top', paddingTop: 10 }]} accessibilityLabel="Reason" />
      {msg ? <Text style={{ color: C.red, fontSize: 12.5, marginTop: 6 }}>{msg}</Text> : null}
    </Overlay>
  );
}

// Shown before Submit All when a line adds to stock already saved today for the same warehouse + SKU
// (or repeats in this list). Nothing is overwritten: each line is saved separately and the totals add up.
function AddUpDialog({ items, onCancel, onConfirm }) {
  return (
    <Overlay
      title="Already saved today" onClose={onCancel} width={720}
      footer={(
        <>
          <Btn label="Cancel" kind="outline" onPress={onCancel} small />
          <Btn label="Add anyway" icon="cloud-upload" onPress={onConfirm} small testID="inv-dup-ok" />
        </>
      )}
    >
      <View style={{ backgroundColor: '#FFF8E6', borderColor: '#F3D58A', borderWidth: 1, borderRadius: 10, padding: 10, marginBottom: 10 }}>
        <Text style={{ color: '#7A5A00', fontSize: 13 }}>
          {items.length === 1 ? 'This SKU already has' : `${items.length} SKUs already have`} stock for the same warehouse and date.
          If you continue, your lines are added on top of it (nothing is overwritten) and the quantities add up.
        </Text>
      </View>
      {items.map((d) => (
        <View key={d.index} style={{ paddingVertical: 9, borderTopWidth: 1, borderTopColor: '#EEF3F1' }}>
          <Text style={{ fontSize: 13.5, fontWeight: '700', color: C.text }}>
            {d.warehouse_code}{d.warehouse_name ? ` · ${d.warehouse_name}` : ''} · {d.sku_name}
          </Text>
          <Text style={{ fontSize: 13, color: '#2B3A42', marginTop: 2 }}>
            Already saved today: <Text style={{ fontWeight: '700' }}>{(d.saved_total || 0).toLocaleString('en-IN')}</Text>
            {' · '}Adding now: <Text style={{ fontWeight: '700' }}>{Number(d.quantity).toLocaleString('en-IN')}</Text>
            {' · '}New total: <Text style={{ fontWeight: '700', color: C.green }}>{(d.total_after || 0).toLocaleString('en-IN')}</Text>
          </Text>
          {d.also_in_list && d.also_in_list.length ? (
            <Text style={{ fontSize: 12, color: '#7A5A00', marginTop: 2 }}>Also in this list: line {d.also_in_list.map((n) => n + 1).join(', ')}</Text>
          ) : null}
        </View>
      ))}
    </Overlay>
  );
}

const HIST_FIELD_FMT = (field, v) => {
  if (v === null || v === undefined || v === '') return '—';
  if (field === 'inv_date' || field === 'mfg_date') return ddmmyyyy(v);
  if (field === 'is_active') return v === 'true' ? 'Active' : 'Withdrawn';
  return v;
};

function HistoryDialog({ row, onClose }) {
  const [data, setData] = useState(null);
  const [err, setErr] = useState('');
  useEffect(() => {
    inventoryAPI.entryHistory(row.id).then(setData).catch((e) => setErr(handleAPIError(e)));
  }, [row.id]);
  return (
    <Overlay title="Line history" onClose={onClose} width={620} footer={<Btn label="Close" kind="outline" onPress={onClose} small />}>
      <Text style={{ fontSize: 13, color: C.text, fontWeight: '600' }}>
        {ddmmyyyy(row.inv_date)} · {row.warehouse_code} · {row.sku_name}
      </Text>
      {err ? <Text style={{ color: C.red, marginTop: 8 }}>{err}</Text> : null}
      {!data && !err ? <ActivityIndicator style={{ margin: 16 }} color={C.green} /> : null}
      {data ? (
        <View style={{ marginTop: 10, gap: 10 }}>
          {data.added_note ? (
            <View style={{ borderWidth: 1, borderColor: '#F3D58A', backgroundColor: '#FFF8E6', borderRadius: 10, padding: 10 }}>
              <Text style={{ fontSize: 12.5, color: '#7A5A00' }}>{data.added_note}</Text>
            </View>
          ) : null}
          {data.events.length === 0 ? <Text style={{ color: C.muted, fontSize: 13 }}>This line has not been changed.</Text> : null}
          {data.events.map((ev) => (
            <View key={ev.change_ref} style={{ borderWidth: 1, borderColor: C.border, borderRadius: 10, padding: 10, backgroundColor: ev.action === 'withdraw' ? '#FDF3F3' : '#F7FBF9' }}>
              <Text style={{ fontSize: 13, fontWeight: '700', color: C.text }}>
                {ev.action === 'withdraw' ? 'Withdrawn' : 'Edited'} by {ev.changed_by} · {stamp(ev.changed_at)}
              </Text>
              {ev.action === 'edit' ? ev.changes.map((c) => (
                <Text key={c.field} style={{ fontSize: 12.5, color: '#2B3A42', marginTop: 2 }}>
                  {c.label}: {HIST_FIELD_FMT(c.field, c.old)} → <Text style={{ fontWeight: '700' }}>{HIST_FIELD_FMT(c.field, c.new)}</Text>
                </Text>
              )) : null}
              <Text style={{ fontSize: 12.5, color: C.sub, marginTop: 4 }}>Reason: {ev.reason}</Text>
            </View>
          ))}
          <Text style={{ fontSize: 12.5, color: C.sub }}>Entered by {data.created_by} · {stamp(data.created_at)}</Text>
        </View>
      ) : null}
    </Overlay>
  );
}

// ── Cases by SKU: stock held on ONE date (days are never added together) ─────
function SkuSummary({ params, active, viewer, reloadKey }) {
  const [on, setOn] = useState(null);
  const [data, setData] = useState(null);
  const [err, setErr] = useState('');
  useEffect(() => { setOn(null); }, [params]);
  useEffect(() => {
    if (!active) return undefined;
    let cancelled = false;
    (async () => {
      setErr('');
      try {
        const res = await inventoryAPI.skuSummary({ ...params, on_date: on || undefined });
        if (!cancelled) setData(res);
      } catch (e) { if (!cancelled) setErr(handleAPIError(e)); }
    })();
    return () => { cancelled = true; };
  }, [params, on, active, reloadKey]);
  const top = data && data.rows.length ? data.rows[0].cases : 0;
  return (
    <View style={card}>
      <View style={{ flexDirection: 'row', alignItems: 'center', gap: 10, flexWrap: 'wrap', marginBottom: 8 }}>
        <MaterialIcons name="inventory-2" size={20} color={C.green} />
        <Text style={{ fontSize: 16, fontWeight: '700', color: C.text, flex: 1 }}>
          Cases/Jars by SKU
          {data && data.on_date ? <Text style={{ color: C.sub, fontWeight: '400', fontSize: 13.5 }}>  ·  stock held on {ddmmyyyy(data.on_date)}</Text> : null}
        </Text>
        {data ? <Text style={{ fontSize: 15, fontWeight: '800', color: C.green }}>{data.total_cases.toLocaleString('en-IN')} cases/jars</Text> : null}
      </View>
      {data && data.dates.length > 1 ? (
        <ScrollView horizontal showsHorizontalScrollIndicator={false} style={{ marginBottom: 8 }}>
          <View style={{ flexDirection: 'row', gap: 6 }}>
            {data.dates.map((d) => (
              <TouchableOpacity key={d} onPress={() => setOn(d)} accessibilityRole="button" accessibilityLabel={`Show ${ddmmyyyy(d)}`}
                style={{ paddingHorizontal: 10, paddingVertical: 5, borderRadius: 14, borderWidth: 1, borderColor: d === data.on_date ? C.green : '#CFDDD7', backgroundColor: d === data.on_date ? C.soft : '#fff' }}>
                <Text style={{ fontSize: 12.5, fontWeight: '700', color: d === data.on_date ? C.green : C.sub }}>{ddmmyyyy(d)}</Text>
              </TouchableOpacity>
            ))}
          </View>
        </ScrollView>
      ) : null}
      {err ? <Text style={{ color: C.red, fontSize: 12.5 }}>{err}</Text> : null}
      {!data && !err ? <ActivityIndicator style={{ margin: 12 }} color={C.green} /> : null}
      {data && data.rows.length === 0 ? <Text style={{ color: C.muted, fontSize: 13, paddingVertical: 10 }}>No stock for the selected filters.</Text> : null}
      {data && data.rows.length > 0 ? (
        <ScrollView style={{ maxHeight: 300 }} nestedScrollEnabled>
          {data.rows.map((r) => (
            <View key={r.sku_name} style={{ paddingVertical: 6, borderTopWidth: 1, borderTopColor: '#EEF3F1' }}>
              <View style={{ flexDirection: 'row', alignItems: 'center', gap: 10 }}>
                <Text style={{ flex: 1, fontSize: 13, color: '#2B3A42' }} numberOfLines={2}>
                  {r.sku_name}
                </Text>
                <Text style={{ fontSize: 13.5, fontWeight: '800', color: C.text, minWidth: 70, textAlign: 'right' }}>{r.cases.toLocaleString('en-IN')}</Text>
              </View>
              <View style={{ height: 5, borderRadius: 3, backgroundColor: '#EAF2EE', marginTop: 4 }}>
                <View style={{ height: 5, borderRadius: 3, backgroundColor: C.teal, width: `${top ? Math.max(2, Math.round((r.cases / top) * 100)) : 0}%` }} />
              </View>
            </View>
          ))}
        </ScrollView>
      ) : null}
    </View>
  );
}

// ── Today header (operator): welcome strip + today's numbers, shown at the top of Inventory View ──
function TodayHeader({ user, lookups, onGo, active, admin, reloadKey }) {
  const whText = (lookups?.warehouses || []).map((w) => (w.name ? `${w.code} — ${w.name}` : w.code)).join('; ');
  const [d, setD] = useState(null);
  const [err, setErr] = useState('');
  const load = useCallback(async () => {
    setErr('');
    try { setD(await inventoryAPI.dashboard()); } catch (e) { setErr(handleAPIError(e)); }
  }, []);
  useEffect(() => { if (active) load(); }, [load, active, reloadKey]);   // fresh numbers each visit and after an edit
  return (
    <View style={{ gap: 16 }}>
      <View style={[card, { flexDirection: 'row', alignItems: 'center', gap: 16, flexWrap: 'wrap' }]}>
        <View style={{ width: 52, height: 52, borderRadius: 14, backgroundColor: C.soft, alignItems: 'center', justifyContent: 'center' }}>
          <MaterialIcons name="inventory" size={28} color={C.green} />
        </View>
        <View style={{ flex: 1, minWidth: 220 }}>
          <Text style={{ fontSize: 20, fontWeight: '800', color: C.deep }}>Welcome{user?.firstName ? `, ${user.firstName}` : ''}</Text>
          <Text style={{ fontSize: 13.5, color: C.sub, marginTop: 3 }}>
            {admin ? "All warehouses. Entry can be tried here, but IT Admin can't submit inventory."
              : whText ? `Your warehouse: ${whText}. Record today's stock here. After Submit All a line can still be edited or withdrawn with a reason until midnight; older lines are locked.`
                : 'No warehouse is assigned to your login yet. Please ask IT Admin.'}
          </Text>
        </View>
        <Btn label="Inventory Entry" icon="add-box" onPress={() => onGo('entry')} />
      </View>
      {err ? <Text style={{ color: C.red }}>{err}</Text> : null}
      {!d && !err ? <ActivityIndicator color={C.green} /> : null}
      {d && (
        <>
          <View style={{ flexDirection: 'row', gap: 12, flexWrap: 'wrap' }}>
            <Stat label="Lines today" value={d.lines_today} icon="list-alt" />
            <Stat label="Cases/Jars today" value={d.cases_today.toLocaleString('en-IN')} icon="inventory-2" />
            {admin ? <Stat label="Warehouses" value={d.warehouses.length} icon="warehouse" /> : null}
          </View>
        </>
      )}
    </View>
  );
}

// ── Inventory Entry (operator) ───────────────────────────────────────────────
let lineSeq = 1;

function EntryPage({ lookups, lines, setLines, readOnly }) {
  const today = lookups.today;
  // Entry is per warehouse (10 Dec 2026): one warehouse = fixed label, several = pick from your own list.
  const whName = (code) => lookups.warehouses.find((w) => w.code === code)?.name || '';
  const fmtWh = (w) => ({ value: w.code, label: w.name ? `${w.code} — ${w.name}` : w.code });
  const whOptions = lookups.warehouses.map(fmtWh);
  const initWh = lookups.warehouses.length === 1 ? lookups.warehouses[0].code : null;

  const blank = { inv_date: today, warehouse_code: initWh, sku: null, quantity: '', batch_no: '', mfg_date: null };
  const [form, setForm] = useState(blank);
  const [fErr, setFErr] = useState({});
  const [upload, setUpload] = useState(null);   // { file_name, total_rows, valid, errors }
  const [checking, setChecking] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [tplBusy, setTplBusy] = useState(false);
  const [tplGuidedBusy, setTplGuidedBusy] = useState(false);
  const [showErrors, setShowErrors] = useState(true);
  const [editLine, setEditLine] = useState(null);     // unsaved line being edited
  const [dupItems, setDupItems] = useState(null);      // lines that add to stock already saved today
  const fileRef = useRef(null);
  const set = (k, v) => { setForm((f) => ({ ...f, [k]: v })); setFErr((e) => ({ ...e, [k]: null })); };
  const addLine = () => {
    const e = {};
    if (!form.warehouse_code) e.warehouse_code = lookups.warehouses.length ? 'Pick a warehouse' : 'No warehouse is assigned to your login yet - ask IT Admin';
    if (!form.sku) e.sku = 'Pick a SKU';
    if (!/^\d+$/.test(String(form.quantity)) || Number(form.quantity) < 1) e.quantity = 'Whole number, 1 or more';
    if (form.mfg_date && form.inv_date && form.mfg_date > form.inv_date) e.mfg_date = 'Must not be after the date';
    setFErr(e);
    if (Object.keys(e).length) return;
    setLines((ls) => [...ls, {
      id: lineSeq++, source: 'manual', inv_date: form.inv_date,
      warehouse_code: form.warehouse_code, warehouse_name: whName(form.warehouse_code),
      sku_code: form.sku.code, sku_name: form.sku.name, quantity: Number(form.quantity),
      batch_no: form.batch_no.trim() || null, mfg_date: form.mfg_date || null,
    }]);
    // keep the warehouse for fast repeated entry
    setForm((f) => ({ ...f, sku: null, quantity: '', batch_no: '', mfg_date: null }));
  };

  const pickFile = () => {
    if (Platform.OS !== 'web') { showAlert('Upload', 'Excel upload is available on the web version.'); return; }
    fileRef.current?.click();
  };
  const onFile = async (ev) => {
    const file = ev.target.files && ev.target.files[0];
    ev.target.value = '';
    if (!file) return;
    if (!/\.xlsx$/i.test(file.name)) { showAlert('Upload', 'Please choose the .xlsx template file.'); return; }
    if (file.size > 5 * 1024 * 1024) { showAlert('Upload', 'The file is larger than 5 MB.'); return; }
    setChecking(true); setUpload(null);
    try {
      const res = await inventoryAPI.uploadCheck(file);
      setUpload(res); setShowErrors(true);
      if (res.valid.length) {
        setLines((ls) => [...ls, ...res.valid.map((v) => ({ ...v, id: lineSeq++, source: 'upload', file_name: res.file_name }))]);
      }
    } catch (e) {
      showAlert('Upload', errDetail(e).message || 'Could not read the file');
    } finally { setChecking(false); }
  };
  const downloadTemplate = async () => {
    if (Platform.OS !== 'web') { showAlert('Template', 'Template download is available on the web version.'); return; }
    setTplBusy(true);
    try { saveBlob(await inventoryAPI.template(), 'Inventory_Upload_Template.xlsx'); }
    catch (e) { showAlert('Template', handleAPIError(e)); }
    finally { setTplBusy(false); }
  };

  const downloadGuidedTemplate = async () => {
    if (Platform.OS !== 'web') { showAlert('Template', 'Template download is available on the web version.'); return; }
    setTplGuidedBusy(true);
    try { saveBlob(await inventoryAPI.templateGuided(), 'Inventory_Upload_Template_Dropdown.xlsx'); }
    catch (e) { showAlert('Template', errDetail(e).message || handleAPIError(e)); }
    finally { setTplGuidedBusy(false); }
  };

  const totalCases = lines.reduce((s, l) => s + (l.quantity || 0), 0);
  const payloadOf = (ls) => {
    const fromUpload = ls.find((l) => l.source === 'upload');
    return {
      source: fromUpload ? 'upload' : 'manual',
      file_name: fromUpload?.file_name || null,
      lines: ls.map(({ inv_date, warehouse_code, sku_code, sku_name, quantity, batch_no, mfg_date }) => ({
        inv_date, warehouse_code, sku_code, sku_name, quantity, batch_no, mfg_date,
      })),
    };
  };
  // sendIdx = positions (in `lines`) of the lines to save; the others stay in the list
  const doSubmit = async (sendIdx) => {
    if (!sendIdx.length) { showAlert('Nothing to save', 'No lines are left to save. Your list is unchanged.'); return; }
    setSubmitting(true);
    const send = sendIdx.map((i) => lines[i]);
    const sendSet = new Set(sendIdx);
    try {
      const res = await inventoryAPI.submit(payloadOf(send));
      const bad = new Map(res.errors.map((er) => [sendIdx[er.index], er.error]));
      setLines((ls) => ls.map((l, i) => ({ ...l, error: bad.get(i) || null })).filter((l, i) => !sendSet.has(i) || l.error));
      setUpload(null);
      showAlert('Saved', `${res.saved} line(s) saved.${res.errors.length ? ` ${res.errors.length} line(s) were not saved — see the reasons in the list.` : ''}`);
    } catch (e) {
      const d = errDetail(e);
      if (Array.isArray(d.errors)) {
        const bad = new Map(d.errors.map((er) => [sendIdx[er.index], er.error]));
        setLines((ls) => ls.map((l, i) => ({ ...l, error: bad.get(i) || null })));
      }
      showAlert('Not saved', d.message || 'Could not save');
    } finally { setSubmitting(false); }
  };
  // Ask first when a line adds to today's stock already saved for the same warehouse + SKU (or repeats in this list)
  const checkAndSubmit = async () => {
    setSubmitting(true);
    try {
      const dup = await inventoryAPI.checkDuplicates(payloadOf(lines));
      if (dup.duplicates.length) { setDupItems(dup.duplicates); setSubmitting(false); return; }
    } catch (e) { /* the warning is advisory: Submit All still validates every line */ }
    setSubmitting(false);
    await doSubmit(lines.map((_, i) => i));
  };
  const submitAll = () => {
    if (!lines.length || readOnly) return;
    confirmAction({
      title: 'Submit All',
      message: `Save ${lines.length} line(s), ${totalCases.toLocaleString('en-IN')} case(s)/jar(s) for today (${ddmmyyyy(today)})?\n\nAfter saving you can still edit or withdraw a line — every change is recorded with its reason.`,
      confirmText: 'Submit All',
      onConfirm: checkAndSubmit,
    });
  };
  const clearAll = () => confirmAction({
    title: 'Clear list', message: 'Remove all lines that are not yet submitted?', confirmText: 'Clear', destructive: true,
    onConfirm: () => { setLines([]); setUpload(null); },
  });

  return (
    <View style={{ gap: 16 }}>
      {readOnly && (
        <View style={[card, { backgroundColor: '#FFF8E6', borderColor: '#F3D58A', flexDirection: 'row', alignItems: 'center', gap: 10 }]} testID="inv-admin-note">
          <MaterialIcons name="info-outline" size={20} color="#7A5A00" />
          <Text style={{ color: '#7A5A00', fontSize: 13.5, flex: 1 }}>
            Preview only: IT Admin can't submit inventory — use a Bisleri Inventory Operator account. You can try the form and check an Excel file here; nothing is saved.
          </Text>
        </View>
      )}
      {/* Bulk upload */}
      <View style={card}>
        <View style={{ flexDirection: 'row', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
          <MaterialIcons name="upload-file" size={22} color={C.green} />
          <View style={{ flex: 1, minWidth: 220 }}>
            <Text style={{ fontSize: 16, fontWeight: '700', color: C.text }}>Bulk upload</Text>
            <Text style={{ fontSize: 12.5, color: C.sub, marginTop: 2 }}>
              Fill the template (max 5,000 rows, 5 MB). Correct rows are added to the list below; rows with errors are listed with the reason.
            </Text>
          </View>
          <Btn label="Download Template" icon="download" kind="outline" onPress={downloadTemplate} busy={tplBusy} small />
          <Btn label="Dropdown Template" icon="arrow-drop-down-circle" kind="outline" onPress={downloadGuidedTemplate} busy={tplGuidedBusy} small />
          <Btn label="Upload Excel" icon="upload" onPress={pickFile} busy={checking} small />
          {Platform.OS === 'web' && (
            <input ref={fileRef} type="file" accept=".xlsx" onChange={onFile} style={{ display: 'none' }} data-testid="inv-file" />
          )}
        </View>
        {upload && (
          <View style={{ marginTop: 14, borderTopWidth: 1, borderTopColor: '#EEF3F1', paddingTop: 12 }}>
            <Text style={{ fontSize: 13.5, color: C.text }}>
              <Text style={{ fontWeight: '700' }}>{upload.file_name}</Text>: {upload.total_rows} row(s) read ·{' '}
              <Text style={{ color: '#1E8A4C', fontWeight: '700' }}>{upload.valid.length} added to the list</Text>
              {upload.errors.length ? <Text style={{ color: C.red, fontWeight: '700' }}> · {upload.errors.length} with errors</Text> : null}
            </Text>
            {upload.errors.length > 0 && (
              <>
                <TouchableOpacity onPress={() => setShowErrors((s) => !s)} style={{ marginTop: 6 }}>
                  <Text style={{ color: C.green, fontWeight: '700', fontSize: 12.5 }}>{showErrors ? 'Hide' : 'Show'} error rows</Text>
                </TouchableOpacity>
                {showErrors && (
                  <ScrollView style={{ maxHeight: 220, marginTop: 6, backgroundColor: '#FDF3F3', borderRadius: 10, padding: 10 }} nestedScrollEnabled>
                    {upload.errors.map((er, i) => (
                      <Text key={i} style={{ fontSize: 12.5, color: '#7A1F1F', marginBottom: 3 }}>
                        <Text style={{ fontWeight: '700' }}>Row {er.row}:</Text> {er.error}
                      </Text>
                    ))}
                  </ScrollView>
                )}
              </>
            )}
          </View>
        )}
      </View>

      {/* Single line: warehouse fixed top right, then one row (wraps on narrow screens) */}
      <View style={[card, { zIndex: 20 }]}>
        <View style={{ flexDirection: 'row', flexWrap: 'wrap', alignItems: 'center', justifyContent: 'space-between', gap: 10, marginBottom: 14, zIndex: 40 }}>
          <Text style={{ fontSize: 16, fontWeight: '700', color: C.text }}>Add single line</Text>
          {whOptions.length <= 1 ? (
            <View style={{ flexDirection: 'row', alignItems: 'center', gap: 8, backgroundColor: C.soft, borderRadius: 10, paddingHorizontal: 12, minHeight: 40, maxWidth: '100%' }}>
              <MaterialIcons name="warehouse" size={18} color={C.green} />
              <Text style={{ fontSize: 12.5, color: C.sub, fontWeight: '600' }}>BIPL warehouse</Text>
              <Text style={{ fontSize: 14, color: C.text, fontWeight: '700', flexShrink: 1 }} numberOfLines={1}>
                {whOptions[0] ? whOptions[0].label : 'No warehouse assigned'}
              </Text>
            </View>
          ) : (
            <View style={{ width: 360, maxWidth: '100%', zIndex: 40 }}>
              <SearchSelect name="BIPL warehouse" options={whOptions} value={form.warehouse_code}
                onChange={(v) => set('warehouse_code', v)} placeholder="Select warehouse *" error={fErr.warehouse_code} />
            </View>
          )}
        </View>
        {fErr.warehouse_code ? <Text style={{ color: C.red, fontSize: 12, textAlign: 'right', marginTop: -8, marginBottom: 8 }}>{fErr.warehouse_code}</Text> : null}
        <View style={{ flexDirection: 'row', flexWrap: 'wrap', alignItems: 'flex-start', gap: 12, zIndex: 30 }}>
          <Field title="Date" flex={0.7} minWidth={120}>
            <View style={[inputStyle(false), { justifyContent: 'center', backgroundColor: '#F4F7F6' }]}>
              <Text style={{ fontSize: 14, color: C.text, fontWeight: '600' }}>{ddmmyyyy(today)}</Text>
            </View>
          </Field>
          <Field title="SKU *" flex={3} minWidth={240} z={38}>
            <SkuPicker value={form.sku} onChange={(v) => set('sku', v)} error={fErr.sku} />
            {fErr.sku ? <Text style={{ color: C.red, fontSize: 12 }}>{fErr.sku}</Text> : null}
          </Field>
          <Field title="Cases/Jars *" minWidth={110} flex={0.8}>
            <TextInput value={String(form.quantity)} onChangeText={(v) => set('quantity', v.replace(/[^0-9]/g, ''))}
              keyboardType="number-pad" placeholder="0" placeholderTextColor={C.muted} style={inputStyle(fErr.quantity)}
              accessibilityLabel="Quantity (cases/jars)" onSubmitEditing={addLine} />
            {fErr.quantity ? <Text style={{ color: C.red, fontSize: 12 }}>{fErr.quantity}</Text> : null}
          </Field>
          <Field title="Batch (optional)" minWidth={130} flex={1}>
            <TextInput value={form.batch_no} onChangeText={(v) => set('batch_no', v)} maxLength={100}
              placeholder="Batch no." placeholderTextColor={C.muted} style={inputStyle(false)} accessibilityLabel="Batch" />
          </Field>
          <Field title="Mfg. date (optional)" minWidth={150} flex={1}>
            <DateField value={dateOf(form.mfg_date)} maxDate={dateOf(form.inv_date)} onChange={(d) => set('mfg_date', isoOf(d))} placeholder="Optional" />
            {fErr.mfg_date ? <Text style={{ color: C.red, fontSize: 12 }}>{fErr.mfg_date}</Text> : null}
          </Field>
          <View style={{ paddingTop: 25 }}>
            <Btn label="Add to list" icon="playlist-add" onPress={addLine} testID="inv-add" />
          </View>
        </View>
      </View>

      {/* Pending list */}
      <View style={card}>
        <View style={{ flexDirection: 'row', alignItems: 'center', gap: 10, flexWrap: 'wrap', marginBottom: 10 }}>
          <Text style={{ fontSize: 16, fontWeight: '700', color: C.text, flex: 1 }}>
            Lines to submit <Text style={{ color: C.sub, fontWeight: '400', fontSize: 13.5 }}>· {lines.length} line(s) · {totalCases.toLocaleString('en-IN')} cases/jars</Text>
          </Text>
          <Btn label="Clear" icon="delete-sweep" kind="danger" onPress={clearAll} disabled={!lines.length || submitting} small />
          <Btn label="Submit All" icon="cloud-upload" onPress={submitAll} disabled={!lines.length || readOnly} busy={submitting} small testID="inv-submit" />
        </View>
        {lines.length === 0 ? (
          <Text style={{ color: C.muted, fontSize: 13, paddingVertical: 16, textAlign: 'center' }}>
            No lines yet — add a line above or upload the Excel template.
          </Text>
        ) : (
          <ScrollView horizontal contentContainerStyle={{ flexGrow: 1 }}>
            <View style={{ minWidth: 800, flexGrow: 1 }}>
              <Row head cells={['Date', 'Warehouse', 'SKU', 'Cases/Jars', 'Batch', 'Mfg. date', '']} widths={ENTRY_W} grows={ENTRY_GROW} />
              {lines.map((l) => (
                <View key={l.id}>
                  <Row
                    widths={ENTRY_W} grows={ENTRY_GROW}
                    cells={[
                      ddmmyyyy(l.inv_date),
                      `${l.warehouse_code}${l.warehouse_name ? ` · ${l.warehouse_name}` : ''}`,
                      l.sku_name || '', String(l.quantity), l.batch_no || '—',
                      l.mfg_date ? ddmmyyyy(l.mfg_date) : '—',
                      <View key="x" style={{ flexDirection: 'row', alignItems: 'center' }}>
                        <TouchableOpacity onPress={() => setEditLine(l)} accessibilityRole="button" accessibilityLabel="Edit line" style={{ padding: 4 }}>
                          <MaterialIcons name="edit" size={18} color={C.green} />
                        </TouchableOpacity>
                        <TouchableOpacity onPress={() => setLines((ls) => ls.filter((x) => x.id !== l.id))}
                          accessibilityRole="button" accessibilityLabel="Remove line" style={{ padding: 4 }}>
                          <MaterialIcons name="close" size={18} color={C.red} />
                        </TouchableOpacity>
                      </View>,
                    ]}
                    tint={l.error ? '#FDF3F3' : null}
                  />
                  {l.error ? <Text style={{ color: C.red, fontSize: 12, paddingHorizontal: 14, paddingBottom: 6, backgroundColor: '#FDF3F3' }}>{l.error}</Text> : null}
                </View>
              ))}
            </View>
          </ScrollView>
        )}
      </View>
      {editLine ? (
        <LineForm
          initial={editLine} lookups={lookups}
          onCancel={() => setEditLine(null)}
          onSubmit={(v) => {
            setLines((ls) => ls.map((l) => (l.id === editLine.id ? {
              ...l, ...v, error: null, warehouse_name: whName(v.warehouse_code),
            } : l)));
            setEditLine(null);
          }}
        />
      ) : null}
      {dupItems ? (
        <AddUpDialog
          items={dupItems}
          onCancel={() => setDupItems(null)}
          onConfirm={() => { setDupItems(null); doSubmit(lines.map((_, i) => i)); }}
        />
      ) : null}
    </View>
  );
}
const ENTRY_W = [100, 200, 240, 100, 100, 100, 76];
const ENTRY_GROW = [0, 3, 4, 1, 1, 1, 0];     // warehouse and SKU share the spare width so the table fills the card

function Row({ cells, widths, head, tint, grows }) {
  return (
    <View style={{
      flexDirection: 'row', alignItems: 'center', paddingHorizontal: 8, paddingVertical: head ? 9 : 8,
      backgroundColor: head ? '#F4FAF7' : tint || '#fff', borderTopWidth: head ? 0 : 1, borderTopColor: '#EEF3F1',
    }}>
      {cells.map((c, i) => (
        <View key={i} style={{ width: widths[i], flexGrow: grows ? (grows[i] || 0) : (i === 3 ? 1 : 0), paddingHorizontal: 6 }}>
          {typeof c === 'string' || typeof c === 'number' ? (
            <Text style={head ? { fontSize: 11.5, fontWeight: '700', color: C.sub, letterSpacing: 0.5 } : { fontSize: 13, color: '#2B3A42' }} numberOfLines={2}>{c}</Text>
          ) : c}
        </View>
      ))}
    </View>
  );
}

// ── Inventory View (one date) / History (range) ──────────────────────────────
const PAGE = 25;

function EntriesPage({ mode, lookups, active, asViewer, readOnly, user, onGo }) {
  const today = lookups.today;
  const viewer = lookups.kind === 'viewer';
  const max = lookups.max_search_days || 92;
  const [from, setFrom] = useState(addDays(today, -6));
  const [to, setTo] = useState(today);
  const [whSel, setWhSel] = useState([]);
  const [showAllWh, setShowAllWh] = useState(false);   // Blinkit: false = only warehouses that have an operator assigned
  const [page, setPage] = useState(1);
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(false);
  const [err, setErr] = useState('');
  const [exporting, setExporting] = useState(false);
  const [showWithdrawn, setShowWithdrawn] = useState(false);
  const [reload, setReload] = useState(0);
  const [dlg, setDlg] = useState(null);      // { kind: 'edit' | 'withdraw' | 'history', row }
  const canEdit = lookups.kind === 'operator' && !asViewer && !readOnly;   // any operator of the warehouse; the server checks it
  // Only today's lines can be edited or withdrawn; older lines are locked (the server enforces it too).
  const isToday = (r) => r.inv_date === today;
  const canHistory = (lookups.kind === 'operator' || lookups.kind === 'admin') && !asViewer;

  const range = mode === 'view' ? [today, today] : [from, to];   // Inventory View = today only; older dates are in History
  const rangeErr = !range[0] || !range[1] ? 'Pick the dates'
    : range[1] < range[0] ? "'To' date is before 'From' date"
      : daysBetween(range[0], range[1]) > max ? `Please choose at most ${max} days` : '';
  const params = useMemo(() => ({
    date_from: range[0], date_to: range[1],
    warehouses: whSel.join(',') || undefined,
    as_viewer: asViewer ? true : undefined,
  }), [range[0], range[1], whSel, asViewer]);  // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => { setPage(1); }, [params, showWithdrawn]);
  useEffect(() => {
    if (!active) return undefined;
    if (rangeErr) { setData(null); return undefined; }
    let cancelled = false;
    (async () => {
      setLoading(true); setErr('');
      try {
        const res = await inventoryAPI.entries({ ...params, withdrawn: showWithdrawn ? true : undefined, page, page_size: PAGE });
        if (!cancelled) setData(res);
      } catch (e) { if (!cancelled) setErr(handleAPIError(e)); }
      if (!cancelled) setLoading(false);
    })();
    return () => { cancelled = true; };
  }, [params, page, rangeErr, active, showWithdrawn, reload]);   // re-reads when the page is shown again

  const doExport = async () => {
    if (Platform.OS !== 'web') { showAlert('Export', 'Excel export is available on the web version.'); return; }
    setExporting(true);
    try { saveBlob(await inventoryAPI.exportXlsx(params), `Inventory_${range[0]}_to_${range[1]}.xlsx`); }
    catch (e) { showAlert('Export', handleAPIError(e)); }
    finally { setExporting(false); }
  };

  const whOptions = lookups.warehouses
    .filter((w) => !viewer || showAllWh || w.assigned || whSel.includes(w.code))
    .map((w) => ({ value: w.code, label: w.name ? `${w.code} — ${w.name}` : w.code }));
  const cols = viewer
    ? [['Date', 100, 0], ['BIPL warehouse', 240, 3], ['SKU', 300, 4], ['Cases/Jars', 100, 1], ['Updated', 160, 1]]
    : [['Date', 96, 0], ['BIPL warehouse', 200, 3], ['SKU', 240, 4], ['Cases/Jars', 90, 1], ['Batch', 90, 1], ['Mfg. date', 96, 1], ['Entered by', 110, 1], ['Updated', 150, 1],
      ...(canHistory ? [['', 104, 0]] : [])];
  const colW = cols.map((c) => c[1]);
  const colG = cols.map((c) => c[2]);
  const updatedCell = (r) => (
    <View>
      <Text style={{ fontSize: 13, color: '#2B3A42' }}>{stamp(r.updated_at)}</Text>
      {r.edited ? (
        <Text style={{ fontSize: 11, fontWeight: '700', color: '#7A5A00', backgroundColor: '#FFF1CC', alignSelf: 'flex-start', paddingHorizontal: 6, borderRadius: 6, marginTop: 2 }}>
          {r.is_active === false ? 'Withdrawn' : 'Edited'}{r.updated_by ? ` · ${r.updated_by}` : ''}
        </Text>
      ) : null}
    </View>
  );
  const actionsCell = (r) => (
    <View style={{ flexDirection: 'row', alignItems: 'center' }}>
      {canEdit && r.is_active !== false && isToday(r) ? (
        <TouchableOpacity onPress={() => setDlg({ kind: 'edit', row: r })} accessibilityRole="button" accessibilityLabel="Edit line" style={{ padding: 5 }}>
          <MaterialIcons name="edit" size={18} color={C.green} />
        </TouchableOpacity>
      ) : null}
      <TouchableOpacity onPress={() => setDlg({ kind: 'history', row: r })} accessibilityRole="button" accessibilityLabel="Line history" style={{ padding: 5 }}>
        <MaterialIcons name="history" size={18} color={C.sub} />
      </TouchableOpacity>
      {canEdit && r.is_active !== false && isToday(r) ? (
        <TouchableOpacity onPress={() => setDlg({ kind: 'withdraw', row: r })} accessibilityRole="button" accessibilityLabel="Withdraw line" style={{ padding: 5 }}>
          <MaterialIcons name="delete-outline" size={18} color={C.red} />
        </TouchableOpacity>
      ) : null}
    </View>
  );
  const cellsOf = (r) => (viewer
    ? [ddmmyyyy(r.inv_date), r.warehouse_name || '—', r.sku_name || '—', String(r.quantity), updatedCell(r)]
    : [ddmmyyyy(r.inv_date), `${r.warehouse_code}${r.warehouse_name ? ` · ${r.warehouse_name}` : ''}`,
      r.sku_name || '', String(r.quantity), r.batch_no || '—', r.mfg_date ? ddmmyyyy(r.mfg_date) : '—',
      r.created_by || '—', updatedCell(r), ...(canHistory ? [actionsCell(r)] : [])]);
  const pages = data ? Math.max(1, Math.ceil(data.total / PAGE)) : 1;

  return (
    <View style={{ gap: 14 }}>
      {mode === 'view' && !viewer ? (
        <TodayHeader user={user} lookups={lookups} onGo={onGo} active={active} admin={lookups.kind === 'admin' || readOnly} reloadKey={reload} />
      ) : null}
      <View style={[card, { zIndex: 20 }]}>
        <View style={{ flexDirection: 'row', flexWrap: 'wrap', gap: 12, alignItems: 'flex-start' }}>
          {mode === 'view' ? (
            <Field title="Date" minWidth={170} flex={0}>
              <Text style={{ fontSize: 15, fontWeight: '700', color: C.deep, paddingTop: 10 }}>Today · {ddmmyyyy(today)}</Text>
            </Field>
          ) : (
            <>
              <Field title="From" minWidth={170} flex={0}>
                <DateField value={dateOf(from)} onChange={(d) => setFrom(isoOf(d))} />
              </Field>
              <Field title="To" minWidth={170} flex={0}>
                <DateField value={dateOf(to)} onChange={(d) => setTo(isoOf(d))} />
              </Field>
            </>
          )}
          <Field title="Warehouses" minWidth={260} flex={1} z={40}>
            <SearchMultiSelect name="Warehouses" options={whOptions} selected={whSel} onChange={setWhSel} allLabel={viewer && !showAllWh ? 'All warehouses with stock entry' : 'All warehouses'} />
          </Field>
          <View style={{ paddingTop: 25, flexDirection: 'row', alignItems: 'center', gap: 14, flexWrap: 'wrap' }}>
            {canHistory ? <Check on={showWithdrawn} onPress={() => setShowWithdrawn((v) => !v)} label="Show withdrawn lines" /> : null}
            <Btn label="Export to Excel" icon="download" onPress={doExport} busy={exporting} disabled={!!rangeErr || !data?.total} />
          </View>
        </View>
        {viewer ? (
          <TouchableOpacity onPress={() => setShowAllWh((v) => !v)} accessibilityRole="button" accessibilityLabel="Show all warehouses" style={{ marginTop: 8, alignSelf: 'flex-start' }}>
            <Text style={{ fontSize: 12.5, color: C.green, fontWeight: '600' }}>{showAllWh ? 'Showing all warehouses · show only warehouses with an operator' : 'Showing warehouses with an operator · show all warehouses'}</Text>
          </TouchableOpacity>
        ) : null}
        {mode === 'history' ? (
          <Text style={{ fontSize: 12, color: rangeErr ? C.red : C.muted, marginTop: 8 }}>
            {rangeErr || `Up to ${max} days per search. Older records are kept — just pick older dates.`}
          </Text>
        ) : rangeErr ? <Text style={{ fontSize: 12, color: C.red, marginTop: 8 }}>{rangeErr}</Text> : null}
      </View>

      {showWithdrawn ? (
        <View style={[card, { backgroundColor: '#FDF3F3', borderColor: '#E7A6A6' }]}>
          <Text style={{ color: '#7A1F1F', fontSize: 13 }}>
            Showing withdrawn lines only. They are left out of every total, summary and export. Use the history button to see who withdrew a line and why.
          </Text>
        </View>
      ) : !rangeErr ? (
        <SkuSummary params={params} active={active} viewer={viewer} reloadKey={reload} />
      ) : null}

      {data && data.no_data_warehouses && data.no_data_warehouses.length ? (
        <View style={[card, { backgroundColor: '#FFF8E6', borderColor: '#F3D58A' }]} testID="inv-no-data">
          <Text style={{ color: '#7A5A00', fontSize: 13.5 }}>
            {`No inventory has been updated for ${data.no_data_warehouses.map((w) => (w.name ? `${w.code} — ${w.name}` : w.code)).join(', ')} in the selected period.`}
          </Text>
        </View>
      ) : null}

      <View style={[card, { padding: 0, overflow: 'hidden' }]}>
        {err ? <Text style={{ color: C.red, padding: 16 }}>{err}</Text> : null}
        <ScrollView horizontal contentContainerStyle={{ flexGrow: 1 }}>
          <View style={{ minWidth: cols.reduce((s, c) => s + c[1], 16), flexGrow: 1 }}>
            <Row head cells={cols.map((c) => c[0])} widths={colW} grows={colG} />
            {loading && !data ? <ActivityIndicator style={{ margin: 24 }} color={C.green} /> : null}
            {data && data.results.map((r) => <Row key={r.id} cells={cellsOf(r)} widths={colW} grows={colG} />)}
            {data && data.results.length === 0 ? (
              <Text style={{ color: C.muted, padding: 24, textAlign: 'center' }}>No inventory for the selected filters.</Text>
            ) : null}
          </View>
        </ScrollView>
        {data && data.total > PAGE && (
          <View style={{ flexDirection: 'row', alignItems: 'center', justifyContent: 'flex-end', gap: 10, padding: 12, borderTopWidth: 1, borderTopColor: '#EEF3F1' }}>
            {loading ? <ActivityIndicator size="small" color={C.green} /> : null}
            <Text style={{ fontSize: 12.5, color: C.sub }}>Page {page} of {pages}</Text>
            <Btn label="Previous" kind="outline" small onPress={() => setPage((p) => Math.max(1, p - 1))} disabled={page <= 1} />
            <Btn label="Next" kind="outline" small onPress={() => setPage((p) => Math.min(pages, p + 1))} disabled={page >= pages} />
          </View>
        )}
      </View>
      {dlg?.kind === 'edit' ? (
        <EditSavedDialog row={dlg.row} lookups={lookups} onClose={() => setDlg(null)}
          onSaved={(m) => { setDlg(null); setReload((n) => n + 1); showAlert('Saved', m); }} />
      ) : null}
      {dlg?.kind === 'withdraw' ? (
        <ReasonDialog
          title="Withdraw this line?" confirmText="Withdraw"
          text={`${ddmmyyyy(dlg.row.inv_date)} · ${dlg.row.warehouse_code} · ${dlg.row.sku_name} — ${dlg.row.quantity} case(s)/jar(s). It will be left out of every view, total and export. The line and your reason stay in its history.`}
          onClose={() => setDlg(null)}
          onConfirm={async (reason) => { await inventoryAPI.withdrawEntry(dlg.row.id, reason); setDlg(null); setReload((n) => n + 1); showAlert('Withdrawn', 'The line was withdrawn. Its history is kept.'); }}
        />
      ) : null}
      {dlg?.kind === 'history' ? <HistoryDialog row={dlg.row} onClose={() => setDlg(null)} /> : null}
    </View>
  );
}

// ── Page frame ───────────────────────────────────────────────────────────────
const TABS = {
  view: { label: 'Inventory View', icon: 'visibility' },
  entry: { label: 'Inventory Entry', icon: 'add-box' },
  history: { label: 'Inventory History', icon: 'history' },
};

export default function InventoryPortal() {
  const router = useRouter();
  const { width } = useWindowDimensions();
  const fixedNav = Platform.OS === 'web' && width >= WIDE_BREAKPOINT;
  const [user, setUser] = useState(null);
  const [lookups, setLookups] = useState(null);
  const [error, setError] = useState('');
  const [tab, setTab] = useState(null);
  const [visited, setVisited] = useState({});
  const [lines, setLines] = useState([]);   // unsaved entry lines survive tab switches
  const [layout, setLayoutState] = useState('operator');   // IT Admin only: 'operator' | 'viewer'

  useEffect(() => {
    getCurrentUser().then(setUser);
    inventoryAPI.lookups()
      .then((l) => {
        let lay = 'operator';
        if (l.kind === 'admin') {
          try { if (typeof window !== 'undefined' && window.localStorage.getItem('inv_admin_layout') === 'viewer') lay = 'viewer'; } catch (e) { /* storage may be blocked */ }
          setLayoutState(lay);
        }
        const first = 'view';   // Inventory View is the landing tab for every layout
        setLookups(l); setTab(first); setVisited({ [first]: true });
      })
      .catch((e) => setError(handleAPIError(e)));
  }, []);

  // Warn before closing / reloading the browser tab with unsaved lines.
  useEffect(() => {
    if (Platform.OS !== 'web' || !lines.length || lookups?.kind === 'admin') return undefined;
    const h = (e) => { e.preventDefault(); e.returnValue = ''; return ''; };
    window.addEventListener('beforeunload', h);
    return () => window.removeEventListener('beforeunload', h);
  }, [lines.length, lookups]);

  const isAdminKind = lookups?.kind === 'admin';
  // What the pages are told they are looking at (IT Admin: the chosen layout).
  const eff = !lookups ? null : isAdminKind ? { ...lookups, kind: layout === 'viewer' ? 'viewer' : 'operator' } : lookups;
  const tabs = !eff ? [] : eff.kind === 'operator' ? ['view', 'entry', 'history'] : ['view', 'history'];
  const go = (t) => { setTab(t); setVisited((v) => ({ ...v, [t]: true })); };
  const setLayout = (lay) => {
    setLayoutState(lay);
    try { if (typeof window !== 'undefined') window.localStorage.setItem('inv_admin_layout', lay); } catch (e) { /* ignore */ }
    if (lay === 'viewer' && tab === 'entry') go('view');
  };
  const isItAdmin = (user?.roles || []).includes('itadmin');
  const appNav = !lookups ? null : {
    title: 'Blinkit Inventory Portal',
    items: tabs.map((t) => ({
      key: t, label: TABS[t].label, icon: TABS[t].icon, active: tab === t, onPress: () => go(t),
      badge: t === 'entry' && lines.length ? String(lines.length) : null,
    })),
  };

  return (
    <AppShell
      appNav={appNav}
      title="Blinkit Inventory Portal"
      backLabel={isItAdmin ? 'Admin Hub' : undefined}
      onBack={isItAdmin ? () => router.replace('/admin-hub') : undefined}
    >
      <ScrollView style={{ flex: 1, backgroundColor: C.bg }} contentContainerStyle={{ padding: 16, paddingBottom: 40 }} keyboardShouldPersistTaps="handled">
        {error ? (
          <View style={[card, { alignItems: 'center', gap: 8 }]}>
            <MaterialIcons name="block" size={32} color={C.red} />
            <Text style={{ color: C.text, fontSize: 15, fontWeight: '700' }}>Inventory Portal unavailable</Text>
            <Text style={{ color: C.sub, textAlign: 'center' }}>{error}</Text>
          </View>
        ) : !lookups ? (
          <ActivityIndicator size="large" color={C.green} style={{ marginTop: 40 }} />
        ) : (
          <>
            {!fixedNav && (
              <ScrollView horizontal showsHorizontalScrollIndicator={false} contentContainerStyle={{ gap: 8, marginBottom: 14 }}>
                {tabs.map((t) => (
                  <TouchableOpacity key={t} onPress={() => go(t)} accessibilityRole="tab" accessibilityState={{ selected: tab === t }}
                    style={{
                      flexDirection: 'row', alignItems: 'center', gap: 6, paddingHorizontal: 14, minHeight: 40, borderRadius: 20,
                      backgroundColor: tab === t ? C.green : '#fff', borderWidth: 1, borderColor: tab === t ? C.green : C.border,
                    }}>
                    <MaterialIcons name={TABS[t].icon} size={16} color={tab === t ? '#fff' : C.green} />
                    <Text style={{ color: tab === t ? '#fff' : C.text, fontWeight: '700', fontSize: 13 }}>
                      {TABS[t].label}{t === 'entry' && lines.length ? ` (${lines.length})` : ''}
                    </Text>
                  </TouchableOpacity>
                ))}
              </ScrollView>
            )}
            {isAdminKind && (
              <View style={[card, { marginBottom: 14, padding: 14, zIndex: 50, flexDirection: 'row', flexWrap: 'wrap', alignItems: 'center', gap: 12 }]} testID="inv-layout-switch">
                <Text style={{ fontSize: 13.5, fontWeight: '700', color: C.text }}>Page layout</Text>
                <View style={{ flexDirection: 'row', borderWidth: 1, borderColor: C.border, borderRadius: 10, overflow: 'hidden' }}>
                  {[['operator', 'Bisleri Operator'], ['viewer', 'Blinkit Viewer']].map(([k, label]) => (
                    <TouchableOpacity key={k} onPress={() => setLayout(k)} accessibilityRole="button" accessibilityState={{ selected: layout === k }}
                      testID={`inv-layout-${k}`}
                      style={{ paddingHorizontal: 16, minHeight: 38, justifyContent: 'center', backgroundColor: layout === k ? C.green : '#fff' }}>
                      <Text style={{ fontWeight: '700', fontSize: 13, color: layout === k ? '#fff' : C.text }}>{label}</Text>
                    </TouchableOpacity>
                  ))}
                </View>
                <Text style={{ fontSize: 12.5, color: C.sub, flexBasis: '100%' }}>
                  {layout === 'viewer'
                    ? 'Shows the pages as a Blinkit Inventory Viewer sees them: one summed row per warehouse, SKU and date.'
                    : 'Shows the pages as a Bisleri Inventory Operator sees them, for all warehouses. Submit is switched off for IT Admin.'}
                </Text>
              </View>
            )}
            {lookups.kind === 'operator' && lookups.warehouses.length === 0 && (
              <View style={[card, { backgroundColor: '#FFF8E6', borderColor: '#F3D58A', marginBottom: 14 }]}>
                <Text style={{ color: '#7A5A00', fontSize: 13.5 }}>
                  No warehouse is assigned to your login yet. Please ask IT Admin to assign one in User Management.
                </Text>
              </View>
            )}
            {visited.entry && <View style={{ display: tab === 'entry' ? 'flex' : 'none' }}><EntryPage lookups={lookups} lines={lines} setLines={setLines} readOnly={isAdminKind} /></View>}
            {visited.view && <View style={{ display: tab === 'view' ? 'flex' : 'none' }}><EntriesPage mode="view" lookups={eff} active={tab === 'view'} asViewer={isAdminKind && layout === 'viewer'} readOnly={isAdminKind} user={user} onGo={go} /></View>}
            {visited.history && <View style={{ display: tab === 'history' ? 'flex' : 'none' }}><EntriesPage mode="history" lookups={eff} active={tab === 'history'} asViewer={isAdminKind && layout === 'viewer'} readOnly={isAdminKind} /></View>}
          </>
        )}
      </ScrollView>
    </AppShell>
  );
}
