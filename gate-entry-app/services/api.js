// services/api.js - MERGED Complete API Suite
import axios from 'axios';
import { storage } from '../utils/storage';
import { Platform } from 'react-native';
import * as Device from 'expo-device';
import { getCurrentUser } from '../utils/jwtUtils';
import { router } from 'expo-router';
import { isPhone, PHONE_DOWNLOAD_MSG } from '../utils/device';

// API URL is set in .env as EXPO_PUBLIC_API_URL
// Server  : EXPO_PUBLIC_API_URL=https://123.63.20.237:19000/api  (through Nginx)
// Local   : EXPO_PUBLIC_API_URL=http://YOUR_LOCAL_IP:8000        (direct to backend)
const getApiUrl = () => {
  return process.env.EXPO_PUBLIC_API_URL;
};

export const API_BASE_URL = getApiUrl();

// Create axios instance
const api = axios.create({
  baseURL: API_BASE_URL,
  timeout: 10000,
  headers: {
    'Content-Type': 'application/json',
  },
});

// Request interceptor to add auth token
api.interceptors.request.use(
  async (config) => {
    // Audit point 5 (Dec 2026): no file downloads on mobile phones, for every role.
    // The server refuses them too; stopping here gives the same clear message at once.
    if (config.responseType === 'blob' && isPhone()) {
      const err = new Error(PHONE_DOWNLOAD_MSG);
      err.config = config;
      err.response = { status: 403, data: { detail: PHONE_DOWNLOAD_MSG } };
      return Promise.reject(err);
    }
    try {
      const token = await storage.getItem('access_token');
      if (token) {
        config.headers.Authorization = `Bearer ${token}`;
      }
    } catch (error) {
      console.warn('Failed to get auth token:', error);
    }
    return config;
  },
  (error) => Promise.reject(error)
);

// Response interceptor for error handling
api.interceptors.response.use(
  (response) => response,
  async (error) => {
    // Handle 401 (session expired) — but NOT for the login endpoint itself
    // "View as user" preview ended or expired (27 Nov 2026): go back to the
    // IT Admin's own session instead of the login page.
    if (error.response?.status === 401 && !error.config?.url?.includes('/login')) {
      try {
        const adminToken = await storage.getItem(VIEW_AS_ADMIN_TOKEN);
        if (adminToken) {
          await storage.setItem('access_token', adminToken);
          await storage.removeItem(VIEW_AS_ADMIN_TOKEN);
          await storage.removeItem(VIEW_AS_INFO);
          router.replace('/admin-hub/user-management');
          return Promise.reject(error);
        }
      } catch (e) { /* fall through to the normal sign-out */ }
    }
    // Restricted token: the password must be changed first (27 Nov 2026)
    if (error.response?.status === 403 && error.response?.data?.detail === 'PASSWORD_CHANGE_REQUIRED') {
      try { router.replace('/change-password'); } catch (e) { /* ignore */ }
      return Promise.reject(error);
    }
    if (error.response?.status === 401 && !error.config?.url?.includes('/login')) {
      try {
        await storage.removeItem('access_token');
        // Set a flag so LoginScreen can show the "session expired" message
        await storage.setItem('session_expired', 'true');
      } catch (storageError) {
        console.warn('Failed to clear auth token:', storageError);
      }
      // Redirect to login screen
      try {
        router.replace('/');
      } catch (navError) {
        console.warn('Navigation failed:', navError);
      }
    }
    return Promise.reject(error);
  }
);

// Auth APIs
// Keys used while an IT Admin is in "View as user" (27 Nov 2026)
export const VIEW_AS_ADMIN_TOKEN = 'view_as_admin_token';
export const VIEW_AS_INFO = 'view_as_info';

export const authAPI = {
  // What must happen before the user can carry on (27 Nov 2026):
  // { has_mobile, password_change_required: null|'legacy'|'policy', view_as_by }
  getAccountStatus: async () => (await api.get('/me/account-status')).data,
  changePassword: async (current_password, new_password) =>
    (await api.post('/me/change-password', { current_password, new_password })).data,
  // Compulsory mobile number (25 Nov 2026) — own account only
  getMobileStatus: async () => {
    const response = await api.get('/me/mobile-status');
    return response.data;
  },
  setMyMobile: async (phone_number) => {
    const response = await api.put('/me/mobile', { phone_number });
    return response.data;
  },
  login: async (credentials) => {
    const response = await api.post('/login', credentials);
    return response.data;
  },
  
  logout: async () => {
    try {
      const response = await api.post('/logout');
      await storage.removeItem('access_token');
      return response.data;
    } catch (error) {
      await storage.removeItem('access_token');
      throw error;
    }
  },
};

// ✅ MERGED: Complete Gate APIs with all features
export const gateAPI = {
  searchRecentDocuments: async (vehicleNo) => {
    if (!vehicleNo?.trim()) {
      throw new Error('Vehicle number is required');
    }
    const response = await api.get(`/search-recent-documents/${vehicleNo.trim()}`);
    return response.data;
  },

  getVehicleStatus: async (vehicleNo) => {
    if (!vehicleNo?.trim()) {
      throw new Error('Vehicle number is required');
    }
    const response = await api.get(`/vehicle-status/${vehicleNo.trim()}`);
    return response.data;
  },

  createBatchGateEntry: async (batchData) => {
    if (!batchData.vehicle_no?.trim()) {
      throw new Error('Vehicle number is required');
    }
    if (!batchData.document_nos || batchData.document_nos.length === 0) {
      throw new Error('At least one document must be selected');
    }
    const response = await api.post('/batch-gate-entry', batchData);
    return response.data;
  },

  createEnhancedBatchGateEntry: async (enhancedBatchData) => {
    if (!enhancedBatchData.vehicle_no?.trim()) {
      throw new Error('Vehicle number is required');
    }
    if (!enhancedBatchData.document_nos || enhancedBatchData.document_nos.length === 0) {
      throw new Error('At least one document must be selected');
    }
          // ✅ ADD: loader_count to integer if present (use isNaN check so 0 is preserved, not converted to null)
  if (enhancedBatchData.loader_count !== undefined && enhancedBatchData.loader_count !== null && enhancedBatchData.loader_count !== '') {
    const parsed = parseInt(enhancedBatchData.loader_count);
    enhancedBatchData.loader_count = isNaN(parsed) ? null : parsed;
  }
          // Convert interlayer_sheet_count to integer (compulsory, defaults to 0)
  {
    const parsed = parseInt(enhancedBatchData.interlayer_sheet_count);
    enhancedBatchData.interlayer_sheet_count = isNaN(parsed) ? 0 : parsed;
  }
    const response = await api.post('/enhanced-batch-gate-entry', enhancedBatchData);
    return response.data;
  },

  createMultiDocumentManualEntry: async (multiEntryData) => {
    if (!multiEntryData.vehicle_no?.trim()) {
      throw new Error('Vehicle number is required');
    }
    if (multiEntryData.no_of_documents < 0) {
      throw new Error('Number of documents must be at least 0');
    }
          // ✅ ADD: Convert loader_count to integer (use isNaN check so 0 is preserved, not converted to null)
  if (multiEntryData.loader_count !== undefined && multiEntryData.loader_count !== null && multiEntryData.loader_count !== '') {
    const parsed = parseInt(multiEntryData.loader_count);
    multiEntryData.loader_count = isNaN(parsed) ? null : parsed;
  }
          // Convert interlayer_sheet_count to integer (compulsory, defaults to 0)
  {
    const parsed = parseInt(multiEntryData.interlayer_sheet_count);
    multiEntryData.interlayer_sheet_count = isNaN(parsed) ? 0 : parsed;
  }
    const response = await api.post('/multi-document-manual-entry', multiEntryData);
    return response.data;
  },

  // getUnassignedDocuments: async (vehicleNo, hoursBack = 8) => {
  //   if (!vehicleNo?.trim()) {
  //     throw new Error('Vehicle number is required');
  //   }
  //   const response = await api.get(`/unassigned-documents/${vehicleNo.trim()}?hours_back=${hoursBack}`);
  //   return response.data;
  // },
  getUnassignedDocuments: async (vehicleNo, hoursBack = 144) => {  // ✅ CHANGED: 8 → 144
  if (!vehicleNo?.trim()) {
    throw new Error('Vehicle number is required');
  }
  const response = await api.get(`/unassigned-documents/${vehicleNo.trim()}?hours_back=${hoursBack}`);
  return response.data;
},

  assignDocumentToManualEntry: async (assignmentData) => {
    if (!assignmentData.insights_id || !assignmentData.document_no) {
      throw new Error('Both insights_id and document_no are required');
    }
    const response = await api.post('/assign-document-to-manual-entry', assignmentData);
    return response.data;
  },

  createGateEntry: async (entryData) => {
    const response = await api.post('/gate-entry', entryData);
    return response.data;
  },
};

// ✅ MERGED: Complete Insights APIs
export const insightsAPI = {
  getFilteredMovements: async (filters) => {
    const filterData = {
      from_date: filters.from_date,
      to_date: filters.to_date,
      site_code: filters.site_code || null,
      warehouse_code: filters.warehouse_code || null,
      movement_type: filters.movement_type || null,
      vehicle_no: filters.vehicle_no || null,
    };
    const response = await api.get('/movements', { params: filterData });
    return response.data;
  },

  // Excel report of ALL rows matching the filters (raw Blob; caller downloads).
  downloadMovementsReport: async (filters) => {
    const response = await api.get('/movements/export', {
      params: {
        from_date: filters.from_date,
        to_date: filters.to_date,
        site_code: filters.site_code || null,
        warehouse_code: filters.warehouse_code || null,
        movement_type: filters.movement_type || null,
        vehicle_no: filters.vehicle_no || null,
      },
      responseType: 'blob',
      timeout: 180000,
    });
    return response.data;
  },

  // KPI totals across ALL rows matching the filters (table is capped at 5000).
  getMovementsSummary: async (filters) => {
    const response = await api.get('/movements/summary', {
      params: {
        from_date: filters.from_date,
        to_date: filters.to_date,
        site_code: filters.site_code || null,
        warehouse_code: filters.warehouse_code || null,
        movement_type: filters.movement_type || null,
        vehicle_no: filters.vehicle_no || null,
      },
      timeout: 60000,
    });
    return response.data;
  },

  updateOperationalData: async (editData) => {
    if (!editData.gate_entry_no) {
      throw new Error('Gate entry number is required');
    }
    const response = await api.put('/update-operational-data', editData);
    return response.data;
  },

  getEditStatistics: async () => {
    const response = await api.get('/edit-statistics');
    return response.data;
  },
};

// Audit trail (26 Nov 2026): optional "reason for change" typed by the IT
// Admin, sent URL-encoded in a header so every existing body stays the same.
const reasonHeaders = (reason) => (reason && reason.trim()
  ? { headers: { 'X-Audit-Reason': encodeURIComponent(reason.trim().slice(0, 500)) } } : {});

// ✅ MERGED: Complete Admin APIs
export const adminAPI = {
  getUserGpLocations: async (username) => {
    const response = await api.get(`/user-gp-locations/${username}`);
    return response.data;
  },
  registerUser: async (userData, reason) => {
    const response = await api.post("/register", userData, reasonHeaders(reason));
    return response.data;
  },

  resetPassword: async (resetData, reason) => {
    const response = await api.post("/reset-password", resetData, reasonHeaders(reason));
    return response.data;
  },

  modifyUser: async (username, data, reason) => {
    const response = await api.put(`/modify-user/${username}`, data, reasonHeaders(reason));
    return response.data;
  },
  updateUser: async (username, data, reason) => {
  const response = await api.put(`/users/${username}/update`, data, reasonHeaders(reason));
  return response.data;
},


  deleteUser: async (username, reason) => {
    const response = await api.delete(`/user/${username}/delete`, reasonHeaders(reason));
    return response.data;
  },

getAdminDashboardStats: async (filters = {}) => {
    const params = new URLSearchParams();
    
    if (filters.site_code) params.append('site_code', filters.site_code);
    if (filters.warehouse_code) params.append('warehouse_code', filters.warehouse_code);
    if (filters.from_date) params.append('from_date', filters.from_date);
    if (filters.to_date) params.append('to_date', filters.to_date);
    
    const url = params.toString() ? `/admin-dashboard-stats?${params}` : '/admin-dashboard-stats';
    const response = await api.get(url);
    return response.data;
  },
  getWarehouses: async () => {
    const response = await api.get("/warehouses");
    return response.data;
  },

  getAdminInsights: async (filters) => {
    const response = await api.get('/movements', { params: filters });
    return response.data;
  },
  // Every user, for the User Management "Users" tab (IT Admin only)
  getUsersOverview: async () => {
    const response = await api.get('/users-overview');
    return response.data;
  },
  searchUsers: async (query) => {
    const response = await api.get(`/search-users`, { params: { q: query } });
    return response.data;
  },

 getAdminRMInsights: async (filters) => {
    const response = await api.get('/rm/entries', { params: filters });
    return response.data;
  },


 getAdminRMStatistics: async (filters = {}) => {
    const params = new URLSearchParams();
    
    if (filters.site_code) params.append('site_code', filters.site_code);
    if (filters.warehouse_code) params.append('warehouse_code', filters.warehouse_code);
    if (filters.from_date) params.append('from_date', filters.from_date);
    if (filters.to_date) params.append('to_date', filters.to_date);
    
    const url = params.toString() ? `/admin-rm-statistics?${params}` : '/admin-rm-statistics';

    const response = await api.get(url);
    return response.data;
  },

   getCombinedStats: async (filters = {}) => {
    try {
      const [fgStats, rmStats] = await Promise.all([
        adminAPI.getAdminDashboardStats(filters),
        rmAPI.getRMStatistics()
      ]);
      
      return {
        fg: fgStats,
        rm: rmStats,
        combined: {
          total_entries: (fgStats.total_movements || 0) + (rmStats.total_entries || 0),
          unique_vehicles: Math.max(fgStats.unique_vehicles || 0, rmStats.unique_vehicles || 0),
          gate_in_total: (fgStats.gate_in || 0) + (rmStats.gate_in_count || 0),
          gate_out_total: (fgStats.gate_out || 0) + (rmStats.gate_out_count || 0)
        }
      };
    } catch (error) {
      console.error('Error getting combined stats:', error);
      return null;
    }
  }

};


// ✅ MERGED: Complete RM APIs from main branch
export const rmAPI = {
  createRMEntry: async (entryData) => {
    if (!entryData.vehicle_no?.trim()) {
      throw new Error('Vehicle number is required');
    }
    if (!entryData.document_no?.trim()) {
      throw new Error('Document number is required');
    }
    if (!entryData.name_of_party?.trim()) {
      throw new Error('Name of Party is required');
    }
    if (!entryData.description_of_material?.trim()) {
      throw new Error('Description of Material is required');
    }
    if (!entryData.quantity?.trim()) {
      throw new Error('Quantity is required');
    }
    
    const response = await api.post('/rm/create-entry', entryData);
    return response.data;
  },

 getAdminFilteredRMEntries: async (filters) => {
    const response = await api.get('/rm/admin-entries', { params: filters });
    return response.data;
  },

  // Enhanced regular filtered entries (keeping backward compatibility)
  getFilteredRMEntries: async (filters) => {
    // For admin users, use admin endpoint; for regular users, use regular endpoint
    try {
      const currentUser = await getCurrentUser();
      if (currentUser && (currentUser.roles?.includes('itadmin') || currentUser.roles?.includes('securityadmin'))) {
        return await rmAPI.getAdminFilteredRMEntries(filters);
      }
    } catch (error) {
      console.log('User check failed, using regular endpoint');
    }
    
    // Regular user endpoint
    const filterData = {
      from_date: filters.from_date,
      to_date: filters.to_date,
      vehicle_no: filters.vehicle_no || null,
      movement_type: filters.movement_type || null
    };
    const response = await api.get('/rm/entries', { params: filterData });
    return response.data;
  },

  // RM Insights "Download Report": Excel of ALL rows matching the filters
  downloadRMReport: async (filters) => {
    const response = await api.get('/rm/export', {
      params: {
        from_date: filters.from_date,
        to_date: filters.to_date,
        site_code: filters.site_code || null,
        warehouse_code: filters.warehouse_code || null,
        movement_type: filters.movement_type || null,
        vehicle_no: filters.vehicle_no || null,
      },
      responseType: 'blob',
      timeout: 180000,
    });
    return response.data;
  },

  updateRMEntry: async (editData) => {
    if (!editData.gate_entry_no) {
      throw new Error('Gate entry number is required');
    }
    const response = await api.put('/rm/update-entry', editData);
    return response.data;
  },

  // KPI totals over EVERY row matching the filters (26 Nov 2026)
  getRMSummary: async (filters) => (await api.get('/rm/summary', {
    params: {
      from_date: filters.from_date,
      to_date: filters.to_date,
      site_code: filters.site_code || null,
      warehouse_code: filters.warehouse_code || null,
      movement_type: filters.movement_type || null,
      vehicle_no: filters.vehicle_no || null,
    },
    timeout: 60000,
  })).data,

  getRMStatistics: async () => {
    const response = await api.get('/rm/statistics');
    return response.data;
  }
};

// ✅ MERGED: All utility functions from main branch
export const documentAssignmentUtils = {
  needsDocumentAssignment: (record) => {
    return record.document_type === "Manual Entry - Pending Assignment" ||
           (record.document_type === "Manual Entry" && !record.document_date);
  },

  canAssignDocument: (record) => {
    return documentAssignmentUtils.needsDocumentAssignment(record) &&
           record.edit_status !== 'expired';
  }
};

export const editStatusUtils = {
  getButtonConfig: (record) => {
    if (!record.edit_button_config) {
      return editStatusUtils.calculateButtonConfig(record);
    }
    return record.edit_button_config;
  },

  isOperationalDataComplete: (record) => {
    return !!(
      record.driver_name && record.driver_name.trim() &&
      record.km_reading && record.km_reading.trim() &&
      record.loader_names && record.loader_names.trim()
    );
  },

  sortByEditPriority: (records) => {
    return records.sort((a, b) => {
      const configA = editStatusUtils.getButtonConfig(a);
      const configB = editStatusUtils.getButtonConfig(b);
      
      const priorityA = editStatusUtils.getPriorityValue(configA);
      const priorityB = editStatusUtils.getPriorityValue(configB);
      
      if (priorityA !== priorityB) {
        return priorityA - priorityB;
      }
      
      const timeA = editStatusUtils.getTimeSinceCreation(a);
      const timeB = editStatusUtils.getTimeSinceCreation(b);
      return timeB - timeA;
    });
  },

  getPriorityValue: (buttonConfig) => {
    const priorityMap = { 'high': 1, 'medium': 2, 'none': 3 };
    return priorityMap[buttonConfig.priority] || 4;
  },

  getTimeSinceCreation: (record) => {
    try {
      const recordDateTime = new Date(`${record.date}T${record.time}`);
      return Date.now() - recordDateTime.getTime();
    } catch (error) {
      return Infinity;
    }
  },

  calculateButtonConfig: (record) => {
    const timeSinceCreation = editStatusUtils.getTimeSinceCreation(record);
    const isWithin48Hours = timeSinceCreation <= 48 * 60 * 60 * 1000;
    const isOperationalComplete = editStatusUtils.isOperationalDataComplete(record);

    if (!isWithin48Hours) {
      return {
        color: 'black',
        text: '⚫ Expired',
        enabled: false,
        priority: 'none',
        action: 'view_only'
      };
    }

    if (!record.can_edit) {
      return {
        color: 'gray',
        text: '🚫 No Access',
        enabled: false,
        priority: 'none',
        action: 'no_access'
      };
    }

    if (!isOperationalComplete) {
      return {
        color: 'yellow',
        text: '⚠️ Complete Info',
        enabled: true,
        priority: 'high',
        action: 'complete_required'
      };
    }

    return {
      color: 'green',
      text: '✅ Edit Details',
      enabled: true,
      priority: 'medium',
      action: 'edit_optional'
    };
  }
};

export const validationAPI = {
  getGateSequenceError: (vehicleStatus, requestedGateType) => {
    if (!vehicleStatus || vehicleStatus.status === "no_history") {
      if (requestedGateType === "Gate-Out") {
        return "First entry for this vehicle must be Gate-In";
      }
      return null;
    }

    if (requestedGateType === "Gate-In" && !vehicleStatus.can_gate_in) {
      return `Vehicle already has Gate-In (${vehicleStatus.last_movement.date}). Must do Gate-Out first.`;
    }

    if (requestedGateType === "Gate-Out" && !vehicleStatus.can_gate_out) {
      return `Vehicle already has Gate-Out (${vehicleStatus.last_movement.date}). Must do Gate-In first.`;
    }

    return null;
  }
};

export const gateHelpers = {
  isEmptyVehicle: (searchResults) => {
    return !searchResults || searchResults.count === 0;
  },

  formatSuccessMessage: (result, isManual = false) => {
    if (isManual) {
      return `Manual ${result.movement_type} completed successfully!\nGate Entry No: ${result.gate_entry_no}\nVehicle: ${result.vehicle_no}`;
    }

    return `${result.movement_type} completed successfully!\nProcessed: ${result.records_processed}/${result.total_requested} documents\nGate Entry No: ${result.gate_entry_no}`;
  }
};

export const handleAPIError = (error) => {
  // ── Network / connectivity errors ──────────────────────────────────────────
  if (error.code === 'ECONNABORTED' || error.message?.includes('timeout')) {
    return "Request timed out. The server is taking too long — please try again.";
  }
  if (!error.response && error.request) {
    return "Cannot reach the server. Please check your internet connection.";
  }

  // ── Client/local errors (thrown before the request) ───────────────────────
  if (!error.response && !error.request && error.message) {
    return error.message;
  }

  if (error.response) {
    const status = error.response.status;
    const detail = error.response.data?.detail || "";

    // "View as user" preview: the server refuses every change (27 Nov 2026)
    if (status === 403 && typeof detail === 'string' && detail.startsWith('Downloads are not available')) {
      return detail;
    }
    if (status === 403 && typeof detail === 'string' && detail.startsWith('VIEW_ONLY')) {
      return 'This is a read-only preview ("View as user") — changes are not allowed.';
    }

    switch (status) {
      // ── 400 Bad Request ────────────────────────────────────────────────────
      case 400:
        if (detail.toLowerCase().includes('already has gate')) {
          return detail; // Gate sequence error — return backend message as-is
        }
        if (detail.toLowerCase().includes('already registered') ||
            detail.toLowerCase().includes('already exists') ||
            detail.toLowerCase().includes('duplicate')) {
          return detail || "This entry already exists. Please check for duplicates.";
        }
        if (detail.toLowerCase().includes('passwords do not match')) {
          return "Passwords do not match. Please re-enter your new password.";
        }
        return detail || "Invalid request. Please check your input and try again.";

      // ── 401 Unauthorised ──────────────────────────────────────────────────
      case 401:
        // Login-specific: server returns "Incorrect username or password"
        if (detail.toLowerCase().includes('incorrect') ||
            detail.toLowerCase().includes('username') ||
            detail.toLowerCase().includes('password')) {
          return "Incorrect username or password. Please try again.";
        }
        // User not found during login
        if (detail.toLowerCase().includes('user not found') ||
            detail.toLowerCase().includes('does not exist')) {
          return "Username not found. Please check your username.";
        }
        // Session / token expired (reached from authenticated routes)
        return "Session expired. Please login again.";

      // ── 403 Forbidden ────────────────────────────────────────────────────
      case 403:
        if (detail.toLowerCase().includes('edit window') ||
            detail.toLowerCase().includes('48 hour')) {
          return "Edit window expired. Records can only be edited within 48 hours of creation.";
        }
        if (detail.toLowerCase().includes('warehouse') ||
            detail.toLowerCase().includes('outside your')) {
          return "Access denied. You can only manage records for your assigned warehouse.";
        }
        return "Access denied. You do not have permission to perform this action.";

      // ── 404 Not Found ────────────────────────────────────────────────────
      case 404:
        if (detail.toLowerCase().includes('user')) {
          return "User not found. Please check the username and try again.";
        }
        if (detail.toLowerCase().includes('warehouse')) {
          return "Warehouse not found. Please check the warehouse code.";
        }
        if (detail.toLowerCase().includes('document')) {
          return "No matching documents found for this vehicle.";
        }
        return detail || "Record not found.";

      // ── 409 Conflict ─────────────────────────────────────────────────────
      case 409:
        return detail || "Duplicate entry. A record with these details already exists.";

      // ── 422 Unprocessable Entity ──────────────────────────────────────────
      case 422:
        return "Invalid input format. Please check all fields and try again.";

      // ── 429 Too Many Requests (login lockout in the app, or nginx rate limit) ─
      case 429:
        return (typeof detail === 'string' && detail) || "Too many attempts. Please wait a few minutes and try again.";

      // ── 500 Internal Server Error ─────────────────────────────────────────
      case 500:
        if (detail.toLowerCase().includes('database') ||
            detail.toLowerCase().includes('migration') ||
            detail.toLowerCase().includes('column')) {
          return "Database setup incomplete. Please contact IT support to run migrations.";
        }
        return "Server error. Please try again. If this persists, contact IT support.";

      // ── Other ─────────────────────────────────────────────────────────────
      default:
        return detail || `Unexpected server response (${status}). Please try again.`;
    }
  }

  return "An unexpected error occurred. Please try again.";
};

// ── Co Packer APIs ────────────────────────────────────────────────────────────
export const copackerAPI = {
  featureStatus: async () => {
    const response = await api.get('/copacker/feature-status');
    return response.data;
  },
  registerLocation: async (locationName) => {
    const response = await api.post('/copacker/register-location', { location_name: locationName });
    return response.data;
  },
  searchLocations: async (q = '') => {
    const response = await api.get('/copacker/locations', { params: { q } });
    return response.data;
  },
  registerAsset: async (locationName, lineNo, assetModelId) => {
    const response = await api.post('/copacker/register-asset', {
      location_name: locationName, line_no: lineNo, asset_model_id: assetModelId,
    });
    return response.data;
  },
  getAssets: async (locationName) => {
    const response = await api.get(`/copacker/assets/${encodeURIComponent(locationName)}`);
    return response.data;
  },
  skuSearch: async (q, field = 'name') => {
    const response = await api.get('/copacker/sku-search', { params: { q, field } });
    return response.data;
  },
  submitEntry: async (formData) => {
    const response = await api.post('/copacker/submit-entry', formData, {
      headers: { 'Content-Type': 'multipart/form-data' },
      timeout: 60000,
    });
    return response.data;
  },
  getEntries: async (location, dateStr) => {
    const params = { location };
    if (dateStr) params.date = dateStr;
    const response = await api.get('/copacker/entries', { params });
    return response.data;
  },
  editQuantity: async (entryId, newQuantity) => {
    const response = await api.put('/copacker/edit-quantity', { entry_id: entryId, new_quantity: newQuantity });
    return response.data;
  },
  editField: async (entryId, fieldName, newValue) => {
    const response = await api.put('/copacker/edit-field', {
      entry_id: entryId, field_name: fieldName, new_value: String(newValue),
    });
    return response.data;
  },
  getEditLogs: async () => {
    const response = await api.get('/copacker/edit-logs');
    return response.data;
  },
  // Phase 2: Session-based capture
  createSession: async (copacker_location, line_no, sku_name, sku_item_id, shift_no, shift_start_time, shift_end_time) => {
    const response = await api.post('/copacker/session/create', {
      copacker_location, line_no,
      sku_name: sku_name || null,
      sku_item_id: sku_item_id || null,
      shift_no: shift_no || null,
      shift_start_time: shift_start_time || null,
      shift_end_time: shift_end_time || null,
    });
    return response.data;
  },
  submitCapture: async (sessionId, formData) => {
    const response = await api.post(
      `/copacker/session/${sessionId}/capture`, formData,
      { headers: { 'Content-Type': 'multipart/form-data' }, timeout: 90000 }
    );
    return response.data;
  },
  getSessions: async (location, dateStr) => {
    const params = {};
    if (location) params.location = location;
    if (dateStr) params.date = dateStr;
    const response = await api.get('/copacker/sessions', { params });
    return response.data;
  },
  getAssetHistory: async (location, q = '') => {
    const response = await api.get('/copacker/asset-history', { params: { location, q } });
    return response.data;
  },
  editCaptureAsset: async (captureId, newAssetModelId) => {
    const response = await api.put('/copacker/capture/edit-asset', {
      capture_id: captureId, new_asset_model_id: newAssetModelId,
    });
    return response.data;
  },
};

// ── Gate Pass APIs (Returnable / Non-Returnable) ─────────────────────────────
// NO EDIT anywhere by design: a wrong pass is cancelled (mandatory reason)
// and recreated. There is deliberately no update call in this API.
// Drops null/undefined/empty-string/empty-array values from a params
// object so an unset filter is simply omitted from the request rather than
// sent as an empty query param. Used by the Reports tab's filter params.
const cleanParams = (params) => {
  const out = {};
  Object.entries(params).forEach(([k, v]) => {
    if (v === null || v === undefined || v === '') return;
    if (Array.isArray(v) && v.length === 0) return;
    out[k] = v;
  });
  return out;
};

export const gatePassAPI = {
  getLocations: async () => {
    const response = await api.get('/gate-pass/locations');
    return response.data;
  },
  getDepartments: async () => {
    const response = await api.get('/gate-pass/departments');
    return response.data;
  },
  getMyLocations: async () => {
    const response = await api.get('/gate-pass/my-locations');
    return response.data;
  },
  getCancelReasons: async () => {
    const response = await api.get('/gate-pass/cancel-reasons');
    return response.data;
  },
  searchVendors: async (q = '') => {
    const response = await api.get('/gate-pass/vendors', { params: { q } });
    return response.data;
  },
  searchCustomers: async (q = '') => {
    const response = await api.get('/gate-pass/customers', { params: { q } });
    return response.data;
  },
  searchAssets: async (q = '') => {
    const response = await api.get('/gate-pass/assets', { params: { q } });
    return response.data;
  },
  searchItems: async (q = '') => {
    const response = await api.get('/gate-pass/items', { params: { q } });
    return response.data;
  },
  // "+ Add new item" from the lookup pop-up — always source='MANUAL', never gets a code.
  createItem: async (itemName) => {
    const response = await api.post('/gate-pass/items', { item_name: itemName });
    return response.data;
  },
  createPass: async (payload) => {
    if (!payload.party_code) throw new Error('Party is required');
    if (!payload.lines || payload.lines.length === 0) throw new Error('At least one item line is required');
    const response = await api.post('/gate-pass', payload);
    return response.data;
  },
  listPasses: async (filters = {}) => {
    const response = await api.get('/gate-pass', { params: filters });
    return response.data;
  },
  getPass: async (passId) => {
    const response = await api.get(`/gate-pass/${passId}`);
    return response.data;
  },
  releasePass: async (passId) => {
    const response = await api.post(`/gate-pass/${passId}/release`);
    return response.data;
  },
  cancelPass: async (passId, cancelReasonId, cancelRemarks = null) => {
    const response = await api.post(`/gate-pass/${passId}/cancel`, {
      cancel_reason_id: cancelReasonId,
      cancel_remarks: cancelRemarks,
    });
    return response.data;
  },
  // Security-side cancel: guard may cancel only while the pass is Released
  // (before they dispatch it). Same reason master as cancelPass above.
  guardCancelPass: async (passId, cancelReasonId, cancelRemarks = null) => {
    const response = await api.post(`/gate-pass/${passId}/guard-cancel`, {
      cancel_reason_id: cancelReasonId,
      cancel_remarks: cancelRemarks,
    });
    return response.data;
  },
  dispatchPass: async (passId, securityRemarks = null) => {
    const response = await api.post(`/gate-pass/${passId}/dispatch`, {
      security_remarks: securityRemarks,
    });
    return response.data;
  },
  inwardPass: async (passId, receipts, securityRemarks = null) => {
    // receipts: [{ line_id, received_qty }] — line-level partial returns
    const response = await api.post(`/gate-pass/${passId}/inward`, {
      receipts,
      security_remarks: securityRemarks,
    });
    return response.data;
  },
  forceClosePass: async (passId, closeReason) => {
    const response = await api.post(`/gate-pass/${passId}/force-close`, {
      close_reason: closeReason,
    });
    return response.data;
  },
  getGuardPending: async (view = 'dispatch', extraFilters = {}) => {
    const response = await api.get('/gate-pass/guard/pending', { params: { view, ...extraFilters } });
    return response.data;
  },
  getDueNotifications: async () => {
    const response = await api.get('/gate-pass/notifications/due');
    return response.data;
  },

  // ── Reports tab (added 1 Oct 2026, filters added 1 Oct 2026) ───────────
  // `params` is a plain object of already-formatted query params (fy,
  // status, pass_type, department, created_from/created_to or
  // dispatch_from/dispatch_to — comma-joined strings for the multi-selects,
  // ISO yyyy-mm-dd strings for dates). Falsy/empty values are dropped so an
  // unset filter is simply omitted rather than sent as "". The download
  // endpoints take the exact same params, so what's on screen is what you
  // get in the file.
  getReportFinancialYears: async () => {
    const response = await api.get('/gate-pass/reports/financial-years');
    return response.data;
  },
  getCreatorReport: async (params = {}) => {
    const response = await api.get('/gate-pass/reports/creator', { params: cleanParams(params) });
    return response.data;
  },
  getDispatcherReport: async (params = {}) => {
    const response = await api.get('/gate-pass/reports/dispatcher', { params: cleanParams(params) });
    return response.data;
  },
  // Both return a raw Blob (responseType 'blob') — caller triggers the
  // browser download (web-only, same pattern as printGatePass.js).
  downloadCreatorReportExcel: async (params = {}) => {
    const response = await api.get('/gate-pass/reports/creator/export', {
      params: cleanParams(params),
      responseType: 'blob',
    });
    return response.data;
  },
  downloadDispatcherReportExcel: async (params = {}) => {
    const response = await api.get('/gate-pass/reports/dispatcher/export', {
      params: cleanParams(params),
      responseType: 'blob',
    });
    return response.data;
  },
};

// RPA process dashboards (IT Admin only)
// ── Blinkit Inventory Portal (26 Nov 2026) ───────────────────────────────────
export const inventoryAPI = {
  lookups: async () => (await api.get('/inventory/lookups')).data,
  searchSkus: async (q) => (await api.get('/inventory/skus', { params: { q } })).data,
  dashboard: async () => (await api.get('/inventory/dashboard')).data,
  submit: async (payload) => (await api.post('/inventory/batches', payload, { timeout: 120000 })).data,
  uploadCheck: async (file) => {
    const fd = new FormData();
    fd.append('file', file, file.name);
    return (await api.post('/inventory/upload/check', fd, {
      headers: { 'Content-Type': 'multipart/form-data' }, timeout: 120000,
    })).data;
  },
  template: async () => (await api.get('/inventory/template', { responseType: 'blob' })).data,
  // Saved lines: duplicate warning, edit / withdraw (reason required) with history, cases by SKU (30 Nov 2026)
  checkDuplicates: async (payload) => (await api.post('/inventory/batches/duplicates', payload, { timeout: 120000 })).data,
  editEntry: async (id, body) => (await api.patch(`/inventory/entries/${id}`, body)).data,
  withdrawEntry: async (id, reason) => (await api.post(`/inventory/entries/${id}/withdraw`, { reason })).data,
  entryHistory: async (id) => (await api.get(`/inventory/entries/${id}/history`)).data,
  skuSummary: async (params) => (await api.get('/inventory/sku-summary', { params })).data,
  templateGuided: async () => (await api.get('/inventory/template/guided', { responseType: 'blob', timeout: 120000 })).data,
  entries: async (params) => (await api.get('/inventory/entries', { params })).data,
  exportXlsx: async (params) => (await api.get('/inventory/export', {
    params, responseType: 'blob', timeout: 180000,
  })).data,
  // IT Admin: an operator's / viewer's portal mapping
  getAccess: async (username) => (await api.get(`/inventory-access/${encodeURIComponent(username)}`)).data,
  setAccess: async (username, body, reason) => (await api.put(`/inventory-access/${encodeURIComponent(username)}`, body, reasonHeaders(reason))).data,
  // IT Admin: Blinkit store master (store picker in User Management)
  getStores: async () => (await api.get('/inventory/stores')).data,
  // IT Admin: which warehouse serves which Blinkit store (30 Nov 2026)
  getMapping: async () => (await api.get('/inventory/mapping')).data,
  setMapping: async (warehouseCode, stores) => (await api.put(`/inventory/mapping/${encodeURIComponent(warehouseCode)}`, { stores })).data,
};

// Security (26 Nov 2026, IT Admin): settings, dormant-account alerts,
// audit trail and the Users access Excel.
// Documents section (27 Nov 2026): kind = 'psd' (IT Admin only) | 'guides'
export const libraryAPI = {
  list: async (kind) => (await api.get(`/library/${kind}`)).data,
  download: async (kind, file) => (await api.get(`/library/${kind}/download`, {
    params: { file }, responseType: 'blob', timeout: 120000,
  })).data,
};

export const securityAPI = {
  // "View as user" — read-only preview (27 Nov 2026)
  startViewAs: async (username) => (await api.post(`/security/view-as/${encodeURIComponent(username)}`)).data,
  endViewAs: async () => (await api.post('/security/view-as/end')).data,
  getSettings: async () => (await api.get('/security/settings')).data,
  saveSettings: async (body) => (await api.put('/security/settings', body)).data,
  getAlerts: async (status = 'open') => (await api.get('/security/alerts', { params: { status } })).data,
  dismissAlert: async (id, reason) => (await api.post(`/security/alerts/${id}/dismiss`, { reason: reason || null })).data,
  runCheckNow: async () => (await api.post('/security/alerts/run-now', {}, { timeout: 120000 })).data,
  getAudit: async (params = {}) => (await api.get('/security/audit', { params })).data,
  exportAudit: async (params = {}) => (await api.get('/security/audit/export', {
    params, responseType: 'blob', timeout: 180000,
  })).data,
  // usernames = null -> every user; [..] -> just these (the filtered list / one user)
  exportUsersAccess: async (usernames = null) => (await api.post('/security/users-access/export', { usernames }, {
    responseType: 'blob', timeout: 180000,
  })).data,
  // Evidence of reviews (audit points 3 and 4, Dec 2026)
  getAuditReviews: async () => (await api.get('/security/audit/reviews')).data,
  addAuditReview: async (body) => (await api.post('/security/audit/reviews', body)).data,
  getAccessReviews: async () => (await api.get('/security/access-reviews')).data,
  addAccessReview: async (body) => (await api.post('/security/access-reviews', body)).data,
};

export const rpaAPI = {
  // Vendor Payment Advice — status counts (respects active filters)
  getVpaSummary: async (params = {}) => {
    const response = await api.get('/rpa/vpa/summary', { params });
    return response.data;
  },
  // Vendor Payment Advice — records grouped by recid
  getVpaRecords: async (params = {}) => {
    const response = await api.get('/rpa/vpa/records', { params });
    return response.data;
  },
  // Vendor Payment Advice — Payment Type filter options (from the data)
  getVpaPaymentTypes: async () => (await api.get('/rpa/vpa/payment-types')).data,
  // Vendor Payment Advice — Download Report (.xlsx, every matching payment)
  downloadVpaReport: async (params = {}) => (await api.get('/rpa/vpa/export', {
    params, responseType: 'blob', timeout: 180000,
  })).data,

  // Monthly Sales Invoice (26 Nov 2026) — customer_invoice_journal
  getMsiFilters: async () => (await api.get('/rpa/msi/filters')).data,
  getMsiSummary: async (params = {}) => (await api.get('/rpa/msi/summary', { params, timeout: 60000 })).data,
  getMsiRecords: async (params = {}) => (await api.get('/rpa/msi/records', { params, timeout: 60000 })).data,
  downloadMsiReport: async (params = {}) => (await api.get('/rpa/msi/export', {
    params, responseType: 'blob', timeout: 180000,
  })).data,

  // Blinkit Sales Invoice (30 Nov 2026) — blinkit_sales_invoice
  getBsiFilters: async () => (await api.get('/rpa/bsi/filters')).data,
  getBsiSummary: async (params = {}) => (await api.get('/rpa/bsi/summary', { params, timeout: 60000 })).data,
  getBsiRecords: async (params = {}) => (await api.get('/rpa/bsi/records', { params, timeout: 60000 })).data,
  downloadBsiReport: async (params = {}) => (await api.get('/rpa/bsi/export', {
    params, responseType: 'blob', timeout: 180000,
  })).data,
};

console.log('API Configuration:', {
  baseURL: API_BASE_URL,
  platform: Platform.OS,
  isDev: __DEV__,
  isDevice: Device.isDevice,
  storageAvailable: storage.isAvailable()
});

export default api;
