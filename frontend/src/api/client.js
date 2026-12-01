/**
 * Denni Coworker Frontend API Client
 * Connects to the dynamic-agents FastAPI backend.
 */

const API_BASE = '/v1';
export const COMPANY_SCOPE_ID = 'Apex-Mobility';

async function handleResponse(response) {
  if (!response.ok) {
    let errorDetail = `Request failed: ${response.status} ${response.statusText}`;
    try {
      const errorJson = await response.json();
      errorDetail = errorJson.detail || errorDetail;
    } catch {
      // fallback to status text
    }
    const error = new Error(errorDetail);
    error.status = response.status;
    throw error;
  }
  return response.json();
}

export const api = {
  // Health & Ready
  async getHealth() {
    const res = await fetch('/health');
    return handleResponse(res);
  },

  async getReady() {
    const res = await fetch('/ready');
    return handleResponse(res);
  },

  // Runs
  async listRuns(limit = 20) {
    const res = await fetch(`${API_BASE}/runs?limit=${limit}`);
    return handleResponse(res);
  },

  async respondToConversation(messages, internetConsent = false, companyId = COMPANY_SCOPE_ID) {
    const res = await fetch(`${API_BASE}/conversation/respond`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        messages,
        internet_consent: internetConsent,
        company_id: companyId,
      }),
    });
    return handleResponse(res);
  },

  async research(task, internetConsent) {
    const res = await fetch(`${API_BASE}/research`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ task, internet_consent: internetConsent }),
    });
    return handleResponse(res);
  },

  async createRun({
    run_id = null,
    text,
    files = [],
    company_id = null,
    case_id = null,
    metadata = {},
    conversation_context = '',
    orchestration_mode = 'supervisor',
    internet_consent = false,
    web_research = null,
  }) {
    const res = await fetch(`${API_BASE}/runs`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        run_id,
        text,
        files,
        company_id,
        case_id,
        metadata,
        conversation_context,
        orchestration_mode,
        internet_consent,
        web_research,
      }),
    });
    return handleResponse(res);
  },

  async getRun(runId) {
    const res = await fetch(`${API_BASE}/runs/${runId}`);
    return handleResponse(res);
  },

  async updateRunRequirements(runId, text) {
    const res = await fetch(`${API_BASE}/runs/${runId}/requirements`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ text }),
    });
    return handleResponse(res);
  },

  async pauseRun(runId) {
    const res = await fetch(`${API_BASE}/runs/${runId}/pause`, { method: 'POST' });
    return handleResponse(res);
  },

  async cancelRun(runId) {
    const res = await fetch(`${API_BASE}/runs/${runId}/cancel`, { method: 'POST' });
    return handleResponse(res);
  },

  async continueRun(runId) {
    const res = await fetch(`${API_BASE}/runs/${runId}/resume`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({}),
    });
    return handleResponse(res);
  },

  async retryFailedRun(runId, {
    new_request = '',
    files = [],
    company_id = null,
    conversation_context = '',
    internet_consent = false,
    web_research = null,
  }) {
    const res = await fetch(`${API_BASE}/runs/${runId}/resume`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        new_request,
        files,
        company_id,
        conversation_context,
        internet_consent,
        web_research,
      }),
    });
    return handleResponse(res);
  },

  async getRunEvents(runId, { after = 0, limit = 100 } = {}) {
    const query = new URLSearchParams({ after: String(after), limit: String(limit) });
    const res = await fetch(`${API_BASE}/runs/${runId}/events?${query}`);
    return handleResponse(res);
  },

  openRunEventStream(runId, after = 0) {
    const query = new URLSearchParams({ after: String(after) });
    return new EventSource(`${API_BASE}/runs/${runId}/events/stream?${query}`);
  },

  async resumeRun(runId, {
    run_id = null,
    resume_token,
    new_request = '',
    files = [],
    company_id = COMPANY_SCOPE_ID,
    conversation_context = '',
  }) {
    const res = await fetch(`${API_BASE}/runs/${runId}/resume`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        run_id,
        resume_token,
        new_request,
        files,
        company_id,
        conversation_context,
      }),
    });
    return handleResponse(res);
  },

  // Multimodal File & Image Upload
  async uploadFile(file) {
    const formData = new FormData();
    formData.append('file', file);
    const res = await fetch(`${API_BASE}/upload`, {
      method: 'POST',
      body: formData,
    });
    return handleResponse(res);
  },

  async runWorkspaceAction({ action, file_path = null, text = '' }) {
    const res = await fetch(`${API_BASE}/actions/run`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ action, file_path, text }),
    });
    return handleResponse(res);
  },

  // Knowledge / RAG
  async uploadKnowledgeDoc(file, companyId = null) {
    const formData = new FormData();
    formData.append('file', file);
    if (companyId) {
      formData.append('company_id', companyId);
    }
    const res = await fetch(`${API_BASE}/knowledge/upload`, {
      method: 'POST',
      body: formData,
    });
    return handleResponse(res);
  },

  async getKnowledgeDocuments(companyId = null) {
    const url = companyId
      ? `${API_BASE}/knowledge/documents?company_id=${encodeURIComponent(companyId)}`
      : `${API_BASE}/knowledge/documents`;
    const res = await fetch(url);
    return handleResponse(res);
  },

  async searchKnowledge(query, companyId = null) {
    const url = companyId
      ? `${API_BASE}/knowledge/search?query=${encodeURIComponent(query)}&company_id=${encodeURIComponent(companyId)}`
      : `${API_BASE}/knowledge/search?query=${encodeURIComponent(query)}`;
    const res = await fetch(url);
    return handleResponse(res);
  },

  async ingestDirectory(directory, companyId = null) {
    const res = await fetch(`${API_BASE}/knowledge/ingest`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ directory, company_id: companyId }),
    });
    return handleResponse(res);
  },

  // Agents Registry
  async getAgentsRegistry() {
    const res = await fetch(`${API_BASE}/agents/registry`);
    return handleResponse(res);
  },

  async clearAgentsRegistry() {
    const res = await fetch(`${API_BASE}/agents/registry`, { method: 'DELETE' });
    return handleResponse(res);
  },

  async getAgentHistory(agentId, limit = 50) {
    const res = await fetch(
      `${API_BASE}/agents/registry/${encodeURIComponent(agentId)}/history?limit=${limit}`,
    );
    return handleResponse(res);
  },

  // Configuration / Setup
  async getConfig() {
    const res = await fetch(`${API_BASE}/config`);
    return handleResponse(res);
  },

  async updateConfig(payload) {
    const res = await fetch(`${API_BASE}/config`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    return handleResponse(res);
  },

  async testConfig(payload) {
    const res = await fetch(`${API_BASE}/config/test`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    return handleResponse(res);
  },

  // Cases
  async listCases() {
    const res = await fetch(`${API_BASE}/cases`);
    return handleResponse(res);
  },

  async getCase(caseId) {
    const res = await fetch(`${API_BASE}/cases/${caseId}`);
    return handleResponse(res);
  },
};
