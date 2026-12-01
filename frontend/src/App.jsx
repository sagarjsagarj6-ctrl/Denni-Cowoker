import React, { useState, useEffect, useRef } from 'react';
import Sidebar from './components/Sidebar';
import ConversationPanel from './components/ConversationPanel';
import AgentsRegisterPanel from './components/AgentsRegisterPanel';
import SetupPanel from './components/SetupPanel';
import DocumentPanel from './components/DocumentPanel';
import WorkflowVisualizer from './components/WorkflowVisualizer';
import { api, COMPANY_SCOPE_ID } from './api/client';
import { PanelRightClose, PanelRightOpen } from 'lucide-react';

const APP_TABS = new Set(['chat', 'agents', 'setup', 'documents']);

function readStoredChoice(key, choices, fallback) {
  try {
    const stored = window.localStorage.getItem(key);
    return choices.includes(stored) ? stored : fallback;
  } catch (error) {
    console.warn(`Failed to restore ${key}:`, error);
    return fallback;
  }
}

function readStoredCompanyId() {
  try {
    const stored = window.localStorage.getItem('denni-company-id');
    return stored !== null && stored.length <= 160 ? stored : COMPANY_SCOPE_ID;
  } catch (error) {
    console.warn('Failed to restore company scope:', error);
    return COMPANY_SCOPE_ID;
  }
}

export default function App() {
  const [activeTab, setActiveTab] = useState(() => (
    readStoredChoice('denni-active-tab', [...APP_TABS], 'chat')
  ));
  const [isSidebarCollapsed, setIsSidebarCollapsed] = useState(false);
  const [isWorkflowOpen, setIsWorkflowOpen] = useState(false);
  const [workspaceMode, setWorkspaceMode] = useState(() => (
    readStoredChoice('denni-workspace-mode', ['chat', 'dynamic'], 'chat')
  ));
  const [companyId, setCompanyId] = useState(readStoredCompanyId);
  const [activeRun, setActiveRun] = useState(null);
  const [messages, setMessages] = useState(() => {
    try {
      const saved = window.localStorage.getItem('denni-chat-history');
      const parsed = saved ? JSON.parse(saved) : [];
      return Array.isArray(parsed) ? parsed : [];
    } catch (error) {
      console.warn('Failed to restore conversation history:', error);
      return [];
    }
  });
  const [isWorkflowLoading, setIsWorkflowLoading] = useState(false);
  const [runProgress, setRunProgress] = useState(null);
  const [eventFeed, setEventFeed] = useState({ runId: null, events: [], status: 'idle' });
  const [runHistory, setRunHistory] = useState([]);
  const [isRunHistoryLoading, setIsRunHistoryLoading] = useState(false);
  const [runHistoryError, setRunHistoryError] = useState('');
  const [currentAttachedFiles, setCurrentAttachedFiles] = useState([]);
  const [serverHealth, setServerHealth] = useState(false);
  const [hasApiKey, setHasApiKey] = useState(false);
  const [availableCases, setAvailableCases] = useState([]);
  const eventRunStatus = runProgress?.status || activeRun?.run?.status;
  const eventRunId = runProgress?.run_id || activeRun?.run?.run_id;
  const eventRunIsActive = ['accepted', 'planning', 'executing', 'verifying', 'paused']
    .includes(eventRunStatus);
  const runEvents = eventFeed.runId === eventRunId ? eventFeed.events : [];
  const eventFeedStatus = eventFeed.runId === eventRunId
    ? eventFeed.status
    : eventRunId ? 'connecting' : 'idle';
  const eventRunStatusRef = useRef(eventRunStatus);

  useEffect(() => {
    eventRunStatusRef.current = eventRunStatus;
  }, [eventRunStatus]);

  useEffect(() => {
    const runId = eventRunId;
    if (!runId) return undefined;

    let cursor = 0;
    let fallbackTimer;
    let pollTimer;
    let stopped = false;
    let fallbackActive = false;
    let eventSource;

    const appendEvents = (newEvents, status = 'live') => {
      setEventFeed((previous) => {
        const bySequence = new Map((previous.runId === runId ? previous.events : []).map((event) => [event.sequence, event]));
        newEvents.forEach((event) => bySequence.set(event.sequence, event));
        const events = [...bySequence.values()].sort((left, right) => left.sequence - right.sequence).slice(-500);
        return { runId, events, status };
      });
    };

    const pollFallback = async () => {
      if (stopped || !fallbackActive) return;
      try {
        let hasMore = false;
        do {
          const page = await api.getRunEvents(runId, { after: cursor, limit: 100 });
          if (stopped || !fallbackActive) return;
          const newEvents = page.events || [];
          const nextCursor = Number(page.next_cursor ?? cursor);
          hasMore = Boolean(page.has_more) && nextCursor > cursor;
          cursor = nextCursor;
          appendEvents(newEvents, 'polling');
        } while (hasMore && !stopped && fallbackActive);

        const terminal = ['completed', 'failed', 'cancelled'].includes(eventRunStatusRef.current);
        if (terminal) {
          fallbackActive = false;
          eventSource?.close();
          appendEvents([], 'complete');
        } else if (!stopped && fallbackActive) {
          pollTimer = window.setTimeout(pollFallback, 1000);
        }
      } catch {
        if (!stopped && fallbackActive) {
          appendEvents([], 'disconnected');
          pollTimer = window.setTimeout(pollFallback, 2500);
        }
      }
    };

    if (typeof EventSource !== 'undefined') {
      eventSource = api.openRunEventStream(runId, cursor);
      eventSource.onopen = () => {
        window.clearTimeout(fallbackTimer);
        window.clearTimeout(pollTimer);
        fallbackActive = false;
        appendEvents([], 'live');
      };
      eventSource.addEventListener('run-event', (message) => {
        try {
          const event = JSON.parse(message.data);
          cursor = Math.max(cursor, Number(event.sequence) || 0);
          appendEvents([event], 'live');
        } catch {
          // Ignore malformed stream frames and keep the cursor at the last valid event.
        }
      });
      eventSource.addEventListener('stream-end', () => {
        window.clearTimeout(fallbackTimer);
        window.clearTimeout(pollTimer);
        fallbackActive = false;
        eventSource.close();
        appendEvents([], 'complete');
      });
      eventSource.onerror = () => {
        if (stopped) return;
        appendEvents([], 'disconnected');
        window.clearTimeout(fallbackTimer);
        fallbackTimer = window.setTimeout(() => {
          if (!stopped && eventSource?.readyState !== EventSource.OPEN) {
            fallbackActive = true;
            void pollFallback();
          }
        }, 1500);
      };
    } else {
      fallbackActive = true;
      void pollFallback();
    }

    return () => {
      stopped = true;
      fallbackActive = false;
      window.clearTimeout(fallbackTimer);
      window.clearTimeout(pollTimer);
      eventSource?.close();
    };
  }, [eventRunId, eventRunIsActive]);
  useEffect(() => {
    const history = messages
      .filter((message) => ['user', 'assistant'].includes(message.sender) && message.text)
      .map(({ id, sender, text, timestamp }) => ({ id, sender, text, timestamp }));
    try {
      window.localStorage.setItem('denni-chat-history', JSON.stringify(history));
    } catch (error) {
      console.warn('Failed to save conversation history:', error);
    }
  }, [messages]);

  useEffect(() => {
    try {
      window.localStorage.setItem('denni-active-tab', activeTab);
      window.localStorage.setItem('denni-workspace-mode', workspaceMode);
      window.localStorage.setItem('denni-company-id', companyId);
    } catch (error) {
      console.warn('Failed to save workspace preferences:', error);
    }
  }, [activeTab, companyId, workspaceMode]);

  // Check health and initial configuration
  useEffect(() => {
    async function init() {
      try {
        const health = await api.getHealth();
        setServerHealth(health.status === 'ok');

        const cfg = await api.getConfig();
        setHasApiKey(cfg.provider_configured);

        const casesData = await api.listCases();
        setAvailableCases(casesData.cases || []);

        // Load recent runs if any
        const runsData = await api.listRuns(20);
        if (runsData.runs?.length) {
          setRunHistory(runsData.runs);
          const latest = runsData.runs[0];
          // Restore the latest run with its team and live progress details.
          const latestDetails = await api.getRun(latest.run_id);
          setActiveRun(latestDetails);
          setRunProgress(latestDetails.run);
        }
      } catch (err) {
        console.warn('Initial setup check warning:', err);
      }
    }
    init();
  }, []);

  // Keep restored or detached runs current after a page refresh, including the
  // state change that follows a cooperative pause or cancellation request.
  useEffect(() => {
    const runId = eventRunId;
    const status = eventRunStatus;
    const activeStatuses = ['accepted', 'planning', 'executing', 'verifying', 'paused'];
    if (isWorkflowLoading || !runId || !activeStatuses.includes(status)) return undefined;

    let stopped = false;
    let timer;
    const refresh = async () => {
      try {
        const details = await api.getRun(runId);
        if (stopped) return;
        setRunProgress(details.run);
        setActiveRun((previous) => ({
          ...previous,
          run: details.run,
          team: details.team || previous?.team,
          snapshot: details.snapshot || previous?.snapshot,
        }));
        if (!activeStatuses.includes(details.run.status)) {
          setIsWorkflowLoading(false);
          return;
        }
      } catch (error) {
        if (!stopped && error.status !== 404) {
          console.warn('Could not refresh the active run:', error);
        }
      }
      if (!stopped) timer = window.setTimeout(refresh, 1000);
    };

    timer = window.setTimeout(refresh, 500);
    return () => {
      stopped = true;
      window.clearTimeout(timer);
    };
  }, [eventRunId, eventRunStatus, isWorkflowLoading]);

  // When a run starts in ConversationPanel:
  const handleRunStart = (text, files, runId) => {
    setWorkspaceMode('dynamic');
    setCurrentAttachedFiles(files);
    setActiveRun(null);
    setRunProgress({ run_id: runId, status: 'accepted', progress: [] });
    setRunHistory((previous) => [
      { run_id: runId, status: 'accepted', started_at: new Date().toISOString() },
      ...previous.filter((run) => run.run_id !== runId),
    ].slice(0, 20));
    setIsWorkflowLoading(true);

    // Keep the live workflow visible while the backend processes the case.
    setIsWorkflowOpen(true);
  };

  const handleWorkspaceModeChange = (mode) => {
    setWorkspaceMode(mode);
    if (mode === 'dynamic') {
      setIsWorkflowOpen(true);
    } else if (!isWorkflowLoading) {
      setIsWorkflowOpen(false);
    }
  };

  const handleRunProgress = (current) => {
    setRunProgress(current.run);
    setActiveRun((previous) => ({
      ...previous,
      run: current.run,
      team: current.team || previous?.team,
      snapshot: current.snapshot || previous?.snapshot,
    }));
  };

  // When run finishes
  const handleRunComplete = (runData) => {
    setIsWorkflowLoading(false);
    if (runData) {
      setActiveRun(runData);
      setRunProgress(runData.run);
      void api.listRuns(20).then((response) => {
        setRunHistory(response.runs || []);
      }).catch((error) => {
        console.warn('Could not refresh execution history:', error);
      });
    }
  };

  const handleSelectRun = async (runId) => {
    if (!runId || runId === (activeRun?.run?.run_id || runProgress?.run_id)) return;
    setIsRunHistoryLoading(true);
    setRunHistoryError('');
    try {
      const details = await api.getRun(runId);
      setActiveRun(details);
      setRunProgress(details.run);
      setCurrentAttachedFiles([]);
      setIsWorkflowLoading(['accepted', 'planning', 'executing', 'verifying', 'paused']
        .includes(details.run.status));
      setWorkspaceMode('dynamic');
      setIsWorkflowOpen(true);
    } catch (error) {
      setRunHistoryError(`Could not load execution: ${error.message}`);
    } finally {
      setIsRunHistoryLoading(false);
    }
  };

  const handleRunControl = async (action) => {
    const runId = runProgress?.run_id || activeRun?.run?.run_id;
    if (!runId) throw new Error('There is no active run to control.');
    const response = action === 'pause'
      ? await api.pauseRun(runId)
      : action === 'resume'
        ? await api.continueRun(runId)
        : await api.cancelRun(runId);
    const current = await api.getRun(runId);
    handleRunProgress(current);
    return response;
  };

  return (
    <div className="app-container">
      {/* Left Navigation Sidebar */}
      <Sidebar
        activeTab={activeTab}
        setActiveTab={setActiveTab}
        isCollapsed={isSidebarCollapsed}
        setIsCollapsed={setIsSidebarCollapsed}
        serverHealth={serverHealth}
        hasApiKey={hasApiKey}
      />

      {/* Main Canvas Area */}
      <main className="main-canvas">
        {/* Canvas Header */}
        <header className="canvas-header">
          <div className="canvas-title-group">
            <span className="canvas-title">
              {activeTab === 'chat' && 'Dynamic Case Conversation Canvas'}
              {activeTab === 'agents' && 'Specialist Agents Register & Roster'}
                {activeTab === 'setup' && 'LLM Provider Setup'}
              {activeTab === 'documents' && 'Company Knowledge Base for RAG Agents'}
            </span>
            <span className="canvas-subtitle">
              {activeTab === 'chat' && 'Multimodal Input & End-to-End Autonomous Orchestration'}
              {activeTab === 'agents' && 'Autonomous roles with scoped tool permissions & policies'}
              {activeTab === 'setup' && 'API Keys, provider endpoints, and model routing'}
              {activeTab === 'documents' && 'Chunked documents, policies, BOMs, and ground truth records'}
            </span>
          </div>

          <div className="canvas-actions">
            {/* Toggle Right Workflow Visualizer button */}
            <button
              className="tool-action-btn"
              onClick={() => setIsWorkflowOpen(!isWorkflowOpen)}
              style={{
                color: isWorkflowOpen ? 'var(--accent-primary)' : 'var(--text-secondary)',
                borderColor: isWorkflowOpen ? 'rgba(99,102,241,0.4)' : 'var(--border-subtle)',
                background: isWorkflowOpen ? 'rgba(99,102,241,0.08)' : 'rgba(15,23,42,0.03)',
              }}
              title="Toggle Live Workflow Visualizer Panel"
            >
              {isWorkflowOpen ? <PanelRightClose size={15} /> : <PanelRightOpen size={15} />}
              <span>{isWorkflowOpen ? 'Hide Workflow Panel' : 'Show Workflow Panel'}</span>
            </button>
          </div>
        </header>

        {/* Canvas Body (renders one of the 4 details panels) */}
        <div className="canvas-content">
          {activeTab === 'chat' && (
            <ConversationPanel
              messages={messages}
              setMessages={setMessages}
              onClearHistory={() => setMessages([])}
              activeRun={activeRun}
              runProgress={runProgress}
              setActiveRun={handleRunComplete}
              onRunStart={handleRunStart}
              onProgressUpdate={handleRunProgress}
              isWorkflowLoading={isWorkflowLoading}
              availableCases={availableCases}
              onOpenWorkflow={() => setIsWorkflowOpen(true)}
              workspaceMode={workspaceMode}
              onWorkspaceModeChange={handleWorkspaceModeChange}
              companyId={companyId}
            />
          )}

          {activeTab === 'agents' && <AgentsRegisterPanel />}

          {activeTab === 'setup' && (
            <SetupPanel
              onConfigUpdated={(cfg) => {
                setHasApiKey(cfg.provider_configured);
              }}
            />
          )}

          {activeTab === 'documents' && (
            <DocumentPanel companyId={companyId} onCompanyIdChange={setCompanyId} />
          )}
        </div>
      </main>

      {/* Dynamic Right Panel (Auto-adjusts & displays workflow animation) */}
      <WorkflowVisualizer
        isOpen={isWorkflowOpen}
        onClose={() => setIsWorkflowOpen(false)}
        activeRun={activeRun}
        runProgress={runProgress}
        runEvents={runEvents}
        eventFeedStatus={eventFeedStatus}
        isWorkflowLoading={isWorkflowLoading}
        attachedFiles={currentAttachedFiles}
        onRunControl={handleRunControl}
        runHistory={runHistory}
        isRunHistoryLoading={isRunHistoryLoading}
        runHistoryError={runHistoryError}
        onSelectRun={handleSelectRun}
      />
    </div>
  );
}
