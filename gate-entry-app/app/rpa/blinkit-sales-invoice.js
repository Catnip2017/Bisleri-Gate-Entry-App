// app/rpa/blinkit-sales-invoice.js
// Blinkit Sales Invoice — RPA dashboard (30 Nov 2026). Same layout as Monthly
// Sales Invoice so the Finance pages feel the same:
//  - search at the top (invoice no., account, customer, your ref, IRN)
//  - KPI cards (Total / Completed / Pending) counting EVERY invoice that
//    matches the filters; tap a status card to filter, tap again to clear
//  - filters: invoice date range (defaults to the last 30 days) and Customer
//    (options read from the data), Download Report (.xlsx)
//  - server-side paging (25 per page), expandable rows (IRN number)
// Data: RPA_Automation.blinkit_sales_invoice via /rpa/bsi/* (IT Admin only).
// Only Pending and Completed invoices exist on this page — the backend never
// reads any other status. created_at and mail_id are not shown; "Email sent"
// is the row's updated_at (Completed invoices only).
import React, { useState, useEffect, useCallback } from 'react';
import {
  View, Text, TextInput, ScrollView, ActivityIndicator, TouchableOpacity, Platform, useWindowDimensions,
} from 'react-native';
import { useRouter } from 'expo-router';
import { MaterialIcons } from '@expo/vector-icons';
import { rpaAPI, handleAPIError } from '../../services/api';
import { getCurrentUser, goToMyHome } from '../../utils/jwtUtils';
import { showAlert } from '../../utils/customModal';
import AppShell from '../../components/ui/AppShell';
import KpiCard from '../../components/ui/KpiCard';
import DataTable from '../../components/ui/DataTable';
import DateField from '../../components/ui/DateField';
import AppButton from '../../components/ui/AppButton';
import { SearchMultiSelect } from '../../components/ui/SearchSelect';
import ResultBar from '../../components/ui/ResultBar';
import { green, colors } from '../../utils/theme';

const PAGE_SIZE = 25;

const fmtDate = (d) => {
  const day = String(d.getDate()).padStart(2, '0');
  const month = String(d.getMonth() + 1).padStart(2, '0');
  return `${d.getFullYear()}-${month}-${day}`;
};
// Default range: the last 30 days
const rangeStart = () => { const d = new Date(); d.setDate(d.getDate() - 30); return d; };
const showDate = (iso) => (iso ? `${iso.slice(8, 10)}-${iso.slice(5, 7)}-${iso.slice(0, 4)}` : '—');
const showDateTime = (s) => (s ? `${showDate(s.slice(0, 10))} ${s.slice(11, 16)}` : '—');

const STATUS_CARDS = [
  { key: 'completed', label: 'Completed', icon: 'task-alt', tint: '#C5E0D6', iconColor: green.deep },
  { key: 'pending', label: 'Pending', icon: 'schedule', tint: '#E0F4F9', iconColor: '#0A6E85' },
];

export default function BlinkitSalesInvoiceScreen() {
  const router = useRouter();
  const { width } = useWindowDimensions();
  const narrow = width < 700;   // phones: fewer columns, rest in the row panel
  const [allowed, setAllowed] = useState(false);

  // Filters — apply on their own (search text: Search button / Enter)
  const [dateFrom, setDateFrom] = useState(rangeStart());
  const [dateTo, setDateTo] = useState(new Date());
  const [customers, setCustomers] = useState([]);
  const [searchDraft, setSearchDraft] = useState('');
  const [appliedSearch, setAppliedSearch] = useState('');
  const [statusFilter, setStatusFilter] = useState('all');
  const [options, setOptions] = useState({ customers: [], first_invoice_date: null, latest_invoice_date: null, total_visible: null });
  // The filters actually used for the data on screen (paging + download)
  const [applied, setApplied] = useState(null);

  const [counts, setCounts] = useState({ total: 0, completed: 0, pending: 0 });
  const [records, setRecords] = useState([]);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);
  const [loading, setLoading] = useState(false);
  const [downloading, setDownloading] = useState(false);

  const currentParams = (over = {}) => {
    const p = {
      date_from: dateFrom ? fmtDate(dateFrom) : undefined,
      date_to: dateTo ? fmtDate(dateTo) : undefined,
      customers: customers.join(',') || undefined,
      search: appliedSearch.trim() || undefined,
      status: statusFilter,
      ...over,
    };
    return p;
  };

  const loadPage = useCallback(async (params, pageNo) => {
    setLoading(true);
    try {
      const data = await rpaAPI.getBsiRecords({ ...params, page: pageNo, page_size: PAGE_SIZE });
      setRecords(data.results || []);
      setTotal(data.total || 0);
      setPage(pageNo);
    } catch (error) {
      showAlert('Error', handleAPIError(error));
    } finally {
      setLoading(false);
    }
  }, []);

  const loadAll = useCallback(async (params) => {
    if (params.date_from && params.date_to && params.date_from > params.date_to) return;   // shown inline
    setApplied(params);
    const { status: _s, ...summaryParams } = params;
    rpaAPI.getBsiSummary(summaryParams).then(setCounts).catch((e) => showAlert('Error', handleAPIError(e)));
    loadPage(params, 1);
  }, [loadPage]);

  // Access check: IT Admin only (same as Vendor Payment Advice)
  useEffect(() => {
    (async () => {
      const user = await getCurrentUser();
      if (!user) { router.replace('/LoginScreen'); return; }
      if (!(user.roles || []).includes('itadmin')) {
        showAlert('Access Denied', 'Only IT Admin can view RPA dashboards.');
        goToMyHome(router);   // own start page (27 Nov 2026)
        return;
      }
      setAllowed(true);
      rpaAPI.getBsiFilters().then((o) => setOptions({ ...o, customers: o.customers || [] }))
        .catch((e) => showAlert('Blinkit Sales Invoice', handleAPIError(e)));
    })();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Filters apply shortly after the last change (also the first load)
  useEffect(() => {
    if (!allowed) return undefined;
    const t = setTimeout(() => loadAll(currentParams()), 300);
    return () => clearTimeout(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [allowed, dateFrom, dateTo, customers, statusFilter, appliedSearch]);

  const handleApply = () => {
    if (searchDraft === appliedSearch) loadAll(currentParams());
    else setAppliedSearch(searchDraft);
  };
  // Emptying the search box brings everything back straight away
  useEffect(() => {
    if (searchDraft === '' && appliedSearch !== '') setAppliedSearch('');
  }, [searchDraft]);   // eslint-disable-line react-hooks/exhaustive-deps

  const dateError = dateFrom && dateTo && fmtDate(dateFrom) > fmtDate(dateTo)
    ? "'Invoice date to' is before 'Invoice date from'" : '';

  const handleClear = () => {
    setDateFrom(rangeStart());
    setDateTo(new Date());
    setCustomers([]);
    setSearchDraft('');
    setAppliedSearch('');
    setStatusFilter('all');   // the filter effect reloads
  };

  const handleStatusTap = (key) => {
    const next = statusFilter === key ? 'all' : key;
    setStatusFilter(next);   // the filter effect reloads
  };

  const handleDownload = async () => {
    if (Platform.OS !== 'web') {
      showAlert('Download', 'Report download is available on the web version.');
      return;
    }
    setDownloading(true);
    try {
      const params = applied || currentParams();
      const blob = await rpaAPI.downloadBsiReport(params);
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = `Blinkit_Sales_Invoice_${params.date_from || 'all'}_to_${params.date_to || 'all'}.xlsx`;
      a.click();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (error) {
      let msg = handleAPIError(error);
      // blob responses carry the server's message inside the blob
      try {
        const txt = await error?.response?.data?.text?.();
        if (txt) msg = JSON.parse(txt).detail || msg;
      } catch (e) { /* keep msg */ }
      showAlert('Download', msg);
    } finally {
      setDownloading(false);
    }
  };

  const columns = [
    { key: 'invoice_number', title: 'Invoice No', flex: 1.2, priority: 1 },
    { key: 'invoice_date', title: 'Invoice Date', flex: 0.9, priority: 1, render: (r) => showDate(r.invoice_date) },
    { key: 'customer_name', title: 'Customer', flex: 1.8, priority: 1 },
    { key: 'invoice_account', title: 'Account', flex: 0.9, priority: narrow ? 2 : 1 },
    { key: 'your_ref', title: 'Your Ref', flex: 1.2, priority: narrow ? 2 : 1, render: (r) => r.your_ref || '—' },
    { key: 'status', title: 'Status', flex: 0.9, priority: 1, render: (r) => (r.status || '—').toUpperCase() },
    { key: 'email_sent_at', title: 'Email sent', flex: 1.1, priority: narrow ? 2 : 1, render: (r) => showDateTime(r.email_sent_at) },
    { key: 'irn_number', title: 'IRN number', priority: 2, render: (r) => r.irn_number || '—' },
  ];

  const totalPages = Math.max(1, Math.ceil(total / PAGE_SIZE));

  if (!allowed) {
    return (
      <View style={{ flex: 1, alignItems: 'center', justifyContent: 'center', backgroundColor: green.tint1 }}>
        <ActivityIndicator size="large" color={colors.primary} />
      </View>
    );
  }

  return (
    <AppShell title="Blinkit Sales Invoice" backLabel="Finance">
    <ScrollView
      // keep the scrollbar's space reserved so the width never jumps (web)
      style={[{ flex: 1, backgroundColor: green.tint1 }, Platform.OS === 'web' ? { scrollbarGutter: 'stable' } : null]}
      contentContainerStyle={{ paddingBottom: 32 }}
    >
      <View style={{ padding: 14 }}>
        {/* Search */}
        <View style={{
          flexDirection: 'row', gap: 8, alignItems: 'center', flexWrap: 'wrap',
          backgroundColor: green.tint2, borderRadius: 12, padding: 12, marginBottom: 14,
          borderWidth: 1, borderColor: '#C5E0D6',
        }}>
          <TextInput
            style={{
              flex: 1, minWidth: 220, backgroundColor: '#fff', borderWidth: 1, borderColor: '#C5E0D6',
              borderRadius: 8, paddingHorizontal: 12, minHeight: 44, fontSize: 14,
            }}
            placeholder="Search invoice no., customer, account, your ref or IRN"
            value={searchDraft}
            onChangeText={setSearchDraft}
            onSubmitEditing={handleApply}
            returnKeyType="search"
          />
          <AppButton title="Search" icon="search" onPress={handleApply} />
          <AppButton title="Clear all" variant="secondary" icon="clear" onPress={handleClear} />
        </View>

        {/* KPI cards — whole filtered set; status cards filter on tap */}
        <View style={{ flexDirection: 'row', flexWrap: 'wrap', gap: 10, marginBottom: 6 }}>
          <KpiCard
            label="Total invoices" value={counts.total} icon="receipt-long"
            tint="#D9EEFA" iconColor="#0C447C"
            selected={statusFilter === 'all'}
            caption={statusFilter === 'all' ? 'showing all' : 'tap to show all'}
            onPress={() => statusFilter !== 'all' && handleStatusTap(statusFilter)}
          />
          {STATUS_CARDS.map((c) => (
            <KpiCard
              key={c.key}
              label={c.label} value={counts[c.key]} icon={c.icon}
              tint={c.tint} iconColor={c.iconColor} emphasized={c.emphasized}
              selected={statusFilter === c.key}
              caption={statusFilter === c.key ? 'filtering' : 'tap to filter'}
              onPress={() => handleStatusTap(c.key)}
            />
          ))}
        </View>

        {/* Filters + Download Report */}
        <View style={{
          backgroundColor: green.tint2, borderRadius: 12, padding: 14, marginTop: 8, marginBottom: 14,
          borderWidth: 1, borderColor: '#C5E0D6', zIndex: 10,
        }}>
          <View style={{ flexDirection: 'row', gap: 12, flexWrap: 'wrap', alignItems: 'flex-end' }}>
            <View style={{ width: 170 }}>
              <DateField label="Invoice date from" value={dateFrom} onChange={setDateFrom} placeholder="Any" />
            </View>
            <View style={{ width: 170 }}>
              <DateField label="Invoice date to" value={dateTo} onChange={setDateTo} placeholder="Any" />
            </View>
            <View style={{ width: 260, zIndex: 30 }}>
              <SearchMultiSelect title="Customer" name="Customer" options={options.customers}
                selected={customers} onChange={setCustomers} allLabel="All customers" />
            </View>
            <View style={{ marginLeft: 'auto' }}>
              <AppButton title="Download Report" icon="download" variant="success"
                onPress={handleDownload} loading={downloading} disabled={total === 0} />
            </View>
          </View>
          {dateError ? <Text style={{ color: '#C62828', fontSize: 12.5, marginTop: 8 }}>{dateError}</Text> : null}
        </View>

        {/* Table */}
        {loading && records.length === 0 ? (
          <View style={{ alignItems: 'center', padding: 32 }}>
            <ActivityIndicator size="large" color={colors.primary} />
            <Text style={{ marginTop: 8, color: green.deep }}>Loading invoices…</Text>
          </View>
        ) : (
          <>
            <ResultBar
              text={`${total.toLocaleString('en-IN')} invoice${total === 1 ? '' : 's'}${total > PAGE_SIZE ? ` — page ${page} of ${totalPages}` : ''}`}
              chips={statusFilter !== 'all' ? [{
                label: `Status: ${statusFilter.toUpperCase()}`,
                color: '#0F6B46',
                onClear: () => setStatusFilter('all'),
              }] : []}
              loading={loading}
            />

            <DataTable
              columns={columns}
              data={records}
              keyExtractor={(r) => String(r.invoice_number)}
              emptyText={
                options.total_visible === 0
                  ? 'No invoices to show yet'
                  : options.latest_invoice_date
                    ? `No invoices match the current filters. Invoices on this page are dated ${showDate(options.first_invoice_date)} to ${showDate(options.latest_invoice_date)} — widen the invoice dates.`
                    : 'No invoices match the current filters'
              }
              detailLayout="row"
            />

            {total > PAGE_SIZE && (
              <View style={{ flexDirection: 'row', justifyContent: 'center', alignItems: 'center', gap: 8, marginTop: 12 }}>
                <TouchableOpacity
                  disabled={page === 1 || loading}
                  onPress={() => loadPage(applied, page - 1)}
                  style={{ width: 48, height: 48, alignItems: 'center', justifyContent: 'center' }}
                  accessibilityLabel="Previous page"
                >
                  <MaterialIcons name="chevron-left" size={26} color={page === 1 ? '#9FB3A7' : green.deep} />
                </TouchableOpacity>
                <Text style={{ fontSize: 13, color: green.deep }}>Page {page} of {totalPages}</Text>
                <TouchableOpacity
                  disabled={page === totalPages || loading}
                  onPress={() => loadPage(applied, page + 1)}
                  style={{ width: 48, height: 48, alignItems: 'center', justifyContent: 'center' }}
                  accessibilityLabel="Next page"
                >
                  <MaterialIcons name="chevron-right" size={26} color={page === totalPages ? '#9FB3A7' : green.deep} />
                </TouchableOpacity>
              </View>
            )}

            <View style={{ flexDirection: 'row', gap: 10, justifyContent: 'center', marginTop: 16 }}>
              <AppButton title="Refresh" icon="refresh" variant="secondary"
                onPress={() => applied && loadAll(applied)} />
            </View>
          </>
        )}
      </View>
    </ScrollView>
    </AppShell>
  );
}
