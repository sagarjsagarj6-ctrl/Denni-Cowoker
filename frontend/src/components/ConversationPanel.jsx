import React, { useState, useRef, useEffect } from 'react';
import { 
  Send, 
  Paperclip, 
  Image as ImageIcon, 
  X, 
  Sparkles, 
  AlertTriangle, 
  CheckCircle2, 
  ShieldAlert, 
  FileCheck, 
  RotateCcw,
  MessageCircle,
  Workflow,
  BookOpen,
  Download,
  FileSpreadsheet,
  FileText,
  ListTodo,
} from 'lucide-react';
import { api, COMPANY_SCOPE_ID } from '../api/client';

const DEMO_CASES = [
  {
    id: 'incident-triage',
    label: 'Software incident',
    prompt: `Triage this software incident. Diagnose likely causes from the supplied log excerpt, separate observed facts from hypotheses, and recommend safe next checks. Do not claim to change or deploy code.\n\nLog excerpt:\n2026-10-29T09:14:02Z ERROR checkout-api request_id=7f2a inventory reservation timed out after 3000ms\n2026-10-29T09:14:05Z WARN checkout-api retry request_id=7f2a attempt=2\n2026-10-29T09:14:08Z ERROR checkout-api request_id=7f2a payment authorization was not started\n2026-10-29T09:14:10Z INFO inventory-api pool_active=50 pool_max=50 queue_depth=184`,
  },
  {
    id: 'current-security-research',
    label: 'Current security research',
    requiresInternet: true,
    prompt: 'Research the current support status and latest official security advisories for Python 3.12. Use official Python sources and authoritative vulnerability advisories, include publication dates and links, and clearly distinguish confirmed facts from recommendations.',
  },
  {
    id: 'financial-analysis',
    label: 'Revenue and margin',
    prompt: `Analyze this sample monthly operating data. Calculate total revenue, total cost, gross profit, gross margin, and the change in gross margin between months. Use the assigned calculator tool to verify the arithmetic. Show the formula and state that these are illustrative figures.\n\nMonth,Revenue,Cost\nJanuary,120000,78000\nFebruary,135000,85000\nMarch,128000,80600`,
  },
];

export default function ConversationPanel({ 
  messages, 
  setMessages, 
  onClearHistory,
  activeRun,
  runProgress,
  setActiveRun, 
  onRunStart, 
  onProgressUpdate,
  isWorkflowLoading, 
  availableCases,
  onOpenWorkflow,
  workspaceMode = 'chat',
  onWorkspaceModeChange,
  companyId = COMPANY_SCOPE_ID,
}) {
  const [inputText, setInputText] = useState('');
  const [orchestrationMode, setOrchestrationMode] = useState('supervisor');
  const [attachments, setAttachments] = useState([]);
  const [uploadingFiles, setUploadingFiles] = useState(false);
  const [isConversationLoading, setIsConversationLoading] = useState(false);
  const [isAmendingRun, setIsAmendingRun] = useState(false);
  const [resumeContext, setResumeContext] = useState(null);
  const [pendingResearch, setPendingResearch] = useState(null);
  const [internetApproved, setInternetApproved] = useState(
    () => window.sessionStorage.getItem('denni-internet-approved') === 'true'
  );
  const [researchApprovalRequired, setResearchApprovalRequired] = useState(false);
  const [demoTaskReady, setDemoTaskReady] = useState(false);
  const [selectedAction, setSelectedAction] = useState(null);
  const fileInputRef = useRef(null);
  const imageInputRef = useRef(null);
  const messagesEndRef = useRef(null);
  const activeRunId = runProgress?.run_id || activeRun?.run?.run_id;
  const activeRunStatus = runProgress?.status || activeRun?.run?.status;
  const canAmendActiveRun = Boolean(
    activeRunId && ['accepted', 'planning', 'executing', 'paused'].includes(activeRunStatus)
  );

  useEffect(() => {
    messagesEndRef.current?.scrollIntoView({ behavior: 'smooth' });
  }, [messages, isWorkflowLoading, isConversationLoading]);

  // Handle file uploads (Images & Documents)
  const handleFileUpload = async (event) => {
    const files = Array.from(event.target.files || []);
    if (!files.length) return;

    setUploadingFiles(true);
    try {
      for (const file of files) {
        const uploaded = await api.uploadFile(file);
        setAttachments((prev) => [
          ...prev,
          {
            name: uploaded.filename,
            path: uploaded.path,
            size: uploaded.size,
            type: uploaded.content_type,
            preview: uploaded.preview_url,
            isImage: uploaded.content_type?.startsWith('image/'),
          },
        ]);
      }
    } catch (err) {
      alert(`File upload failed: ${err.message}`);
    } finally {
      setUploadingFiles(false);
      event.target.value = '';
    }
  };

  const removeAttachment = (index) => {
    setAttachments((prev) => prev.filter((_, i) => i !== index));
  };

  const runTask = async ({
    taskText,
    filePaths,
    internetRequired = false,
    internetConsent = internetApproved,
    conversationContext = '',
    selectedOrchestrationMode = orchestrationMode,
    retryRunContext = null,
  }) => {
    const webResearch = retryRunContext
      ? retryRunContext.web_research
      : internetRequired
        ? await api.research(taskText, internetConsent)
        : null;
    const requestCompanyId = retryRunContext ? retryRunContext.company_id : companyId;
    const requestConversationContext = retryRunContext
      ? retryRunContext.conversation_context
      : conversationContext;
    const requestInternetConsent = retryRunContext
      ? retryRunContext.internet_consent
      : internetConsent;

    if (webResearch && !retryRunContext) {
      setMessages((prev) => [
        ...prev,
        {
          id: `research_${Date.now()}`,
          sender: 'assistant',
          text: webResearch.answer,
          sources: webResearch.sources || [],
          timestamp: new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }),
        },
      ]);
    }

    const runId = retryRunContext?.run_id
      || `run_${window.crypto.randomUUID().replaceAll('-', '')}`;
    onRunStart(taskText, filePaths, runId);
    let pollProgress = true;
    let pollTimer = null;
    let retryStarted = !retryRunContext;
    const refreshProgress = async () => {
      try {
        const current = await api.getRun(runId);
        onProgressUpdate(current);
        if (retryRunContext && (
          current.run.status !== 'failed'
          || current.run.progress.length > retryRunContext.progress_count
        )) {
          retryStarted = true;
        }
        if (['completed', 'failed', 'cancelled'].includes(current.run.status)) {
          if (!retryRunContext || retryStarted) {
            pollProgress = false;
            return;
          }
        }
      } catch (error) {
        // The first read can race the run record creation; keep polling for it.
        if (error.status !== 404) {
          console.warn('Could not refresh live case progress:', error);
        }
      }
      if (pollProgress) pollTimer = window.setTimeout(refreshProgress, 500);
    };

    const runRequest = retryRunContext
      ? api.retryFailedRun(retryRunContext.run_id, {
          new_request: retryRunContext.request_text,
          files: retryRunContext.files,
          company_id: requestCompanyId,
          conversation_context: requestConversationContext,
          internet_consent: requestInternetConsent,
          web_research: webResearch,
        })
      : resumeContext
      ? api.resumeRun(resumeContext.runId, {
          run_id: runId,
          resume_token: resumeContext.token,
          new_request: taskText,
          files: filePaths,
          company_id: requestCompanyId,
          conversation_context: requestConversationContext,
        })
      : api.createRun({
          run_id: runId,
          text: taskText,
          files: filePaths,
          company_id: requestCompanyId,
          conversation_context: conversationContext,
          orchestration_mode: selectedOrchestrationMode,
          internet_consent: requestInternetConsent,
          web_research: webResearch,
        });

    void refreshProgress();
    let response;
    try {
      response = await runRequest;
    } finally {
      pollProgress = false;
      window.clearTimeout(pollTimer);
    }

    const runRecord = response.run;
    const token = response.resume_token;
    setResumeContext(null);

    const agentMsg = {
      id: runRecord.run_id,
      sender: 'agent',
      run: runRecord,
      team: response.team,
      snapshot: response.snapshot,
      resume_token: token,
      retry_context: {
        run_id: runRecord.run_id,
        request_text: taskText,
        files: [...filePaths],
        company_id: requestCompanyId,
        conversation_context: requestConversationContext,
        internet_consent: requestInternetConsent,
        web_research: webResearch,
        progress_count: runRecord.progress.length,
      },
      timestamp: new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }),
    };

    setMessages((previous) => retryRunContext
      ? previous.map((message) => (
          message.id === retryRunContext.run_id ? agentMsg : message
        ))
      : [...previous, agentMsg]);
    setActiveRun({
      run: runRecord,
      team: response.team,
      snapshot: response.snapshot,
      resume_token: token,
    });
  };

  const approveInternet = async () => {
    if (!pendingResearch) return;
    const pending = pendingResearch;
    setPendingResearch(null);
    window.sessionStorage.setItem('denni-internet-approved', 'true');
    setInternetApproved(true);
    setIsConversationLoading(true);
    try {
      await runTask({ ...pending, internetRequired: true, internetConsent: true });
    } catch (err) {
      setActiveRun(null);
      setMessages((prev) => [
        ...prev,
        {
          id: `err_${Date.now()}`,
          sender: 'error',
          text: `I couldn't complete the research: ${err.message}`,
          timestamp: new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }),
        },
      ]);
    } finally {
      setIsConversationLoading(false);
    }
  };

  const continueWithoutInternet = async () => {
    if (!pendingResearch) return;
    const pending = pendingResearch;
    setPendingResearch(null);
    setIsConversationLoading(true);
    try {
      await runTask(pending);
    } catch (err) {
      setActiveRun(null);
      setMessages((prev) => [
        ...prev,
        {
          id: `err_${Date.now()}`,
          sender: 'error',
          text: `I couldn't continue: ${err.message}`,
          timestamp: new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }),
        },
      ]);
    } finally {
      setIsConversationLoading(false);
    }
  };

  // Clarify requests before running a multi-agent task; only search after consent.
  const handleSubmit = async (e) => {
    e?.preventDefault();
    if (canAmendActiveRun) {
      if (!inputText.trim() || isAmendingRun) return;
      const amendment = inputText.trim();
      const timestamp = new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
      setInputText('');
      setIsAmendingRun(true);
      setMessages((prev) => [...prev, {
        id: `usr_update_${Date.now()}`,
        sender: 'user',
        text: amendment,
        timestamp,
      }]);
      try {
        await api.updateRunRequirements(activeRunId, amendment);
        setMessages((prev) => [...prev, {
          id: `assistant_update_${Date.now()}`,
          sender: 'assistant',
          text: 'Requirement update queued. The Master Agent will replan at the next safe task boundary and keep completed work that is still valid.',
          timestamp: new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }),
        }]);
      } catch (error) {
        setMessages((prev) => [...prev, {
          id: `err_update_${Date.now()}`,
          sender: 'error',
          text: `I couldn't queue that update: ${error.message}`,
          timestamp: new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }),
        }]);
      } finally {
        setIsAmendingRun(false);
      }
      return;
    }
    if (
      (!inputText.trim() && attachments.length === 0) ||
      isWorkflowLoading ||
      isConversationLoading ||
      pendingResearch
    ) return;

    const userText = inputText.trim() || (
      selectedAction === 'csv_workbook'
        ? 'Build an Excel summary from the attached CSV.'
        : selectedAction === 'extract_text'
          ? 'Extract readable text from the attached document.'
          : 'Analyze attached evidence and provide cross-functional recommendation.'
    );
    const filePaths = attachments.map((a) => a.path);
    const requestedAction = selectedAction;

    const userMsg = {
      id: `usr_${Date.now()}`,
      sender: 'user',
      text: userText,
      attachments: [...attachments],
      timestamp: new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }),
    };

    setMessages((prev) => [...prev, userMsg]);
    setInputText('');
    setAttachments([]);
    setSelectedAction(null);

    try {
      if (requestedAction) {
        setIsConversationLoading(true);
        const artifact = await api.runWorkspaceAction({
          action: requestedAction,
          file_path: requestedAction === 'task_tracker' ? null : filePaths[0],
          text: requestedAction === 'task_tracker' ? userText : '',
        });
        setMessages((prev) => [
          ...prev,
          {
            id: `action_${Date.now()}`,
            sender: 'assistant',
            text: artifact.message,
            artifact,
            timestamp: new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }),
          },
        ]);
        return;
      }

      let taskText = userText;
      let internetRequired = false;
      const conversationContext = messages
        .filter((message) => ['user', 'assistant'].includes(message.sender) && message.text)
        .slice(-12)
        .map((message) => `${message.sender === 'user' ? 'User' : 'Assistant'}: ${message.text}`)
        .join('\n')
        .slice(-16_000);
      if (demoTaskReady) {
        setDemoTaskReady(false);
        if (researchApprovalRequired) {
          setPendingResearch({
            taskText: userText,
            filePaths,
            conversationContext,
            requiresCurrentSources: true,
          });
          setResearchApprovalRequired(false);
          return;
        }
        setResearchApprovalRequired(false);
        await runTask({ taskText: userText, filePaths, conversationContext });
        return;
      }
      const shouldStartWorkflowDirectly =
        filePaths.length > 0 || Boolean(resumeContext) || userText.length > 8_000;

      if (!shouldStartWorkflowDirectly) {
        setIsConversationLoading(true);
        const conversationHistory = [
          ...messages
            .filter((message) => ['user', 'assistant'].includes(message.sender) && message.text)
            .slice(-99)
            .map((message) => ({
              role: message.sender,
              content: message.text,
            })),
          { role: 'user', content: userText },
        ];
        let totalChars = 0;
        const boundedHistory = conversationHistory.reverse().filter((turn) => {
          if (turn.content.length > 8_000 || totalChars + turn.content.length > 40_000) {
            return false;
          }
          totalChars += turn.content.length;
          return true;
        }).reverse();
        const intake = await api.respondToConversation(
          boundedHistory,
          internetApproved,
          companyId
        );

        if (intake.message) {
          const replyText = intake.action === 'process' && workspaceMode === 'chat'
            ? `${intake.message}\n\nI’m ready to run this with the specialist team. Switch to Dynamic mode when you’re ready.`
            : intake.message;
          setMessages((prev) => [
            ...prev,
            {
              id: `assistant_${Date.now()}`,
              sender: 'assistant',
              text: replyText,
              timestamp: new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }),
            },
          ]);
        }

        if (intake.internet_required && !internetApproved) {
          setPendingResearch({
            taskText: intake.task?.trim() || userText,
            filePaths,
            conversationContext,
          });
          return;
        }

        if (intake.action === 'reply') return;
        if (workspaceMode === 'chat') return;
        taskText = intake.task?.trim() || userText;
        internetRequired = intake.internet_required;
      }

      await runTask({
        taskText,
        filePaths,
        internetRequired,
        conversationContext,
      });
    } catch (err) {
      setActiveRun(null);
      const errorMsg = {
        id: `err_${Date.now()}`,
        sender: 'error',
        text: `I couldn't continue: ${err.message}`,
        timestamp: new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }),
      };
      setMessages((prev) => [...prev, errorMsg]);
    } finally {
      setIsConversationLoading(false);
    }
  };

  // Load preset sample case
  const handleLoadCase = async (caseId) => {
    setDemoTaskReady(false);
    setResearchApprovalRequired(false);
    try {
      const caseData = await api.getCase(caseId);
      setInputText(caseData.prompt);
      // Pre-attach files
      if (caseData.files?.length) {
        setAttachments(
          caseData.files.map((f) => ({
            name: f.name,
            path: f.path,
            size: f.size,
            type: 'text/markdown',
            isImage: false,
          }))
        );
      }
    } catch (err) {
      console.error('Failed to load case:', err);
    }
  };

  const handleLoadDemo = (demo) => {
    setInputText(demo.prompt);
    setAttachments([]);
    setResumeContext(null);
    setResearchApprovalRequired(Boolean(demo.requiresInternet));
    setDemoTaskReady(true);
    onWorkspaceModeChange?.('dynamic');
  };

  const handleResumeClick = (runId, token) => {
    setResumeContext({ runId, token });
    setInputText(`Follow-up inquiry on previous verification gates: `);
  };

  const handleRetryFailed = async (retryRunContext) => {
    setResumeContext(null);
    setIsConversationLoading(true);
    try {
      await runTask({
        taskText: retryRunContext.request_text,
        filePaths: retryRunContext.files,
        internetConsent: retryRunContext.internet_consent,
        conversationContext: retryRunContext.conversation_context,
        retryRunContext,
      });
    } catch (error) {
      setMessages((previous) => [
        ...previous,
        {
          id: `retry_error_${Date.now()}`,
          sender: 'error',
          text: `I couldn't retry the failed tasks: ${error.message}`,
          timestamp: new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }),
        },
      ]);
    } finally {
      setIsConversationLoading(false);
    }
  };

  return (
    <div className="chat-container">
      <div className="workspace-mode-bar">
        <div className="workspace-mode-controls" role="group" aria-label="Workspace mode">
          <button
            type="button"
            className={`workspace-mode-button ${workspaceMode === 'chat' ? 'active' : ''}`}
            aria-pressed={workspaceMode === 'chat'}
            disabled={isWorkflowLoading || isConversationLoading}
            onClick={() => onWorkspaceModeChange?.('chat')}
          >
            <MessageCircle size={15} /> Chat Mode
          </button>
          <button
            type="button"
            className={`workspace-mode-button ${workspaceMode === 'dynamic' ? 'active' : ''}`}
            aria-pressed={workspaceMode === 'dynamic'}
            disabled={isWorkflowLoading || isConversationLoading}
            onClick={() => onWorkspaceModeChange?.('dynamic')}
          >
            <Workflow size={15} /> Dynamic Mode
          </button>
        </div>
        <p className="workspace-mode-description">
          {workspaceMode === 'chat'
            ? 'Talk through a request; switch to Dynamic to run the specialist team.'
            : 'Send work to one capable agent or a supervisor led specialist team.'}
        </p>
        {workspaceMode === 'dynamic' && (
          <label className="execution-mode-picker">
            <span>Execution</span>
            <select
              aria-label="Dynamic execution mode"
              value={orchestrationMode}
              disabled={isWorkflowLoading || isConversationLoading}
              onChange={(event) => setOrchestrationMode(event.target.value)}
            >
              <option value="supervisor">Supervisor team</option>
              <option value="single_agent">Single agent</option>
            </select>
          </label>
        )}
        <span className="shared-rag-badge" title={`Both modes use the ${companyId || 'shared'} company knowledge scope`}>
          <BookOpen size={13} /> Shared RAG
        </span>
      </div>
      {/* Messages Feed */}
      <div className="chat-messages">
        {messages.length === 0 && (
          <div style={{ textAlign: 'center', margin: 'auto', maxWidth: '600px', padding: '32px 16px' }}>
            <div style={{
              width: 56,
              height: 56,
              borderRadius: 16,
              background: 'linear-gradient(135deg, rgba(99,102,241,0.2), rgba(6,182,212,0.2))',
              color: 'var(--accent-primary)',
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'center',
              margin: '0 auto 16px',
              boxShadow: '0 0 24px var(--accent-glow)'
            }}>
              <Sparkles size={28} />
            </div>
            <h2 style={{ fontFamily: 'var(--font-heading)', fontSize: 22, fontWeight: 700, marginBottom: 8 }}>
              Dynamic Multi-Agent Case Workspace
            </h2>
            <p style={{ color: 'var(--text-secondary)', fontSize: 13, lineHeight: 1.6, marginBottom: 24 }}>
              Tell me what you want to change or ask a question. I’ll clarify any missing details, then send a clear request to the specialist team. You can attach company documents whenever you’re ready.
            </p>

          </div>
        )}

        {messages.map((msg) => (
          <div key={msg.id} className={`message-item ${msg.sender}`}>
            <div className={`avatar-circle ${msg.sender === 'assistant' ? 'agent' : msg.sender}`}>
              {msg.sender === 'user' ? 'U' : <Sparkles size={18} />}
            </div>

            <div className="message-bubble">
              {msg.sender === 'user' && (
                <div className="user-bubble-content">
                  <div>{msg.text}</div>
                  {msg.attachments?.length > 0 && (
                    <div className="user-files-grid">
                      {msg.attachments.map((att, i) => (
                        <div key={i} className="user-file-item">
                          {att.preview ? (
                            <img src={att.preview} alt={att.name} style={{ width: 18, height: 18, borderRadius: 3 }} />
                          ) : (
                            <Paperclip size={12} />
                          )}
                          <span>{att.name}</span>
                        </div>
                      ))}
                    </div>
                  )}
                  <div style={{ fontSize: 10, color: 'var(--text-muted)', textAlign: 'right', marginTop: 4 }}>
                    {msg.timestamp}
                  </div>
                </div>
              )}

              {msg.sender === 'assistant' && (
                <div className="assistant-bubble-content">
                  <div>{msg.text}</div>
                  {msg.artifact && (
                    <a
                      className="artifact-download-link"
                      href={msg.artifact.download_url}
                      download={msg.artifact.filename}
                    >
                      <Download size={15} />
                      Download {msg.artifact.filename}
                    </a>
                  )}
                  {msg.sources?.length > 0 && (
                    <div style={{ marginTop: 10, fontSize: 12 }}>
                      <strong>Web sources</strong>
                      <ul style={{ paddingLeft: 18, marginTop: 4 }}>
                        {msg.sources.map((source) => (
                          <li key={source.url}>
                            <a href={source.url} target="_blank" rel="noreferrer">
                              {source.title || source.url}
                            </a>
                          </li>
                        ))}
                      </ul>
                    </div>
                  )}
                  <div className="assistant-message-time">{msg.timestamp}</div>
                </div>
              )}

              {msg.sender === 'agent' && msg.run && (
                <div className="run-response-card">
                  {/* Decision Banner */}
                  <div className={`decision-banner ${msg.run.decision?.outcome || 'insufficient_evidence'}`}>
                    <div className="decision-title-row">
                      <ShieldAlert size={20} />
                      <span>
                        Outcome:{' '}
                        <strong>
                          {msg.run.decision?.outcome?.replace('_', ' ').toUpperCase() || 'INSUFFICIENT EVIDENCE'}
                        </strong>
                      </span>
                    </div>
                    {msg.run.verification && (
                      <div className="decision-score-badge">
                        Verification Gate Score: {Math.round(msg.run.verification.score * 100)}%
                      </div>
                    )}
                  </div>

                  {/* Rationale */}
                  {msg.run.decision?.rationale && (
                    <div className="card-section">
                      <div className="card-section-title">Master Orchestrator Rationale</div>
                      <p style={{ fontSize: 13, color: 'var(--text-secondary)', lineHeight: 1.5 }}>
                        {msg.run.decision.rationale}
                      </p>
                    </div>
                  )}

                  {/* Critical Risks Detected */}
                  {msg.run.decision?.critical_risks?.length > 0 && (
                    <div className="card-section">
                      <div className="card-section-title" style={{ color: 'var(--accent-amber)' }}>
                        <AlertTriangle size={14} /> Contradictions & Critical Risks Surfaced
                      </div>
                      <ul className="risks-list">
                        {msg.run.decision.critical_risks.map((risk, idx) => (
                          <li key={idx} className="risk-item">
                            <AlertTriangle size={14} />
                            <span>{risk}</span>
                          </li>
                        ))}
                      </ul>
                    </div>
                  )}

                  {/* Conditions & Actionable Tests */}
                  {msg.run.decision?.conditions?.length > 0 && (
                    <div className="card-section">
                      <div className="card-section-title">Mandatory Approval Conditions</div>
                      <ul className="conditions-list">
                        {msg.run.decision.conditions.map((cond, idx) => (
                          <li key={idx} className="condition-item">
                            <CheckCircle2 size={14} color="var(--accent-emerald)" />
                            <span>{cond}</span>
                          </li>
                        ))}
                      </ul>
                    </div>
                  )}

                  {/* Required Validation Tests */}
                  {msg.run.decision?.required_tests?.length > 0 && (
                    <div className="card-section">
                      <div className="card-section-title">Required Gated Qualification Tests</div>
                      <ul className="conditions-list">
                        {msg.run.decision.required_tests.map((test, idx) => (
                          <li key={idx} className="condition-item">
                            <FileCheck size={14} color="var(--accent-cyan)" />
                            <span>{test}</span>
                          </li>
                        ))}
                      </ul>
                    </div>
                  )}

                  {/* Evidence Refs */}
                  {msg.run.decision?.evidence_refs?.length > 0 && (
                    <div className="card-section">
                      <div className="card-section-title">Cited Evidence IDs</div>
                      <div className="evidence-tags-row">
                        {msg.run.decision.evidence_refs.map((ref, idx) => (
                          <span key={idx} className="evidence-tag">{ref}</span>
                        ))}
                      </div>
                    </div>
                  )}

                  {/* Footer & Resume Token */}
                  <div className="card-footer-bar">
                    <div style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
                      <span title="Unique Run ID">Run: {msg.run.run_id?.slice(0, 14)}...</span>
                      <span>Model Calls: {msg.run.model_calls}</span>
                      <span>Tool Calls: {msg.run.tool_calls}</span>
                    </div>

                    <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                      {msg.run.status === 'failed'
                        && msg.run.team_id
                        && msg.run.input_fingerprint
                        && msg.retry_context
                        && (
                          <button
                            className="tool-action-btn"
                            onClick={() => void handleRetryFailed(msg.retry_context)}
                            disabled={isWorkflowLoading || isConversationLoading}
                            title="Retry failed and incomplete tasks while reusing only fingerprint-matched successful checkpoints"
                          >
                            <RotateCcw size={12} /> Retry Failed Tasks
                          </button>
                        )}
                      {msg.resume_token && (
                        <button
                          className="tool-action-btn"
                          onClick={() => handleResumeClick(msg.run.run_id, msg.resume_token)}
                          title="Continue investigation from this exact state"
                        >
                          <RotateCcw size={12} /> Follow-up with Resume Token
                        </button>
                      )}
                      <button 
                        className="tool-action-btn"
                        onClick={() => {
                          setActiveRun(msg);
                          onOpenWorkflow();
                        }}
                        style={{ color: 'var(--accent-primary)', borderColor: 'rgba(99,102,241,0.3)' }}
                      >
                        Inspect Live Flow →
                      </button>
                    </div>
                  </div>
                </div>
              )}

              {msg.sender === 'error' && (
                <div style={{
                  padding: '12px 16px',
                  borderRadius: 12,
                  background: 'rgba(244,63,94,0.1)',
                  border: '1px solid rgba(244,63,94,0.3)',
                  color: '#9f1239',
                  fontSize: 13
                }}>
                  {msg.text}
                </div>
              )}
            </div>
          </div>
        ))}

        {pendingResearch && (
          <div
            role="group"
            aria-label="Internet research permission"
            style={{
              margin: '0 52px',
              padding: 16,
              border: '1px solid var(--border-subtle)',
              borderRadius: 12,
              background: 'var(--bg-card)',
            }}
          >
            <div style={{ fontWeight: 600 }}>This task would benefit from current web research.</div>
            <p style={{ margin: '6px 0 12px', color: 'var(--text-secondary)', fontSize: 12 }}>
              {pendingResearch.requiresCurrentSources
                ? 'This example needs up-to-date sources. Allow Google Search for this browser session? No search happens unless you approve.'
                : 'Allow Google Search for this browser session? No web search happens unless you approve.'}
            </p>
            <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
              <button className="tool-action-btn" onClick={approveInternet} disabled={isConversationLoading}>
                Allow for this session and continue
              </button>
              <button className="tool-action-btn" onClick={continueWithoutInternet} disabled={isConversationLoading}>
                Continue without web
              </button>
            </div>
          </div>
        )}

        <div ref={messagesEndRef} />
      </div>

      {/* Clean Text & Image Input Bar */}
      <div className="chat-input-wrapper">
        {/* Preset pill bar */}
        <div className="case-presets-bar">
          <span style={{ fontSize: 11, color: 'var(--text-muted)', fontWeight: 600 }}>Operations:</span>
          <button
            type="button"
            className={`preset-chip ${selectedAction === 'csv_workbook' ? 'active' : ''}`}
            onClick={() => setSelectedAction((current) => current === 'csv_workbook' ? null : 'csv_workbook')}
            title="Attach a CSV, then create an Excel workbook with statistics and a chart"
          >
            <FileSpreadsheet size={13} /> CSV to Excel
          </button>
          <button
            type="button"
            className={`preset-chip ${selectedAction === 'extract_text' ? 'active' : ''}`}
            onClick={() => setSelectedAction((current) => current === 'extract_text' ? null : 'extract_text')}
            title="Attach a PDF, DOCX, or TXT file to extract its text"
          >
            <FileText size={13} /> Extract document text
          </button>
          <button
            type="button"
            className={`preset-chip ${selectedAction === 'task_tracker' ? 'active' : ''}`}
            onClick={() => setSelectedAction((current) => current === 'task_tracker' ? null : 'task_tracker')}
            title="Turn task notes into a downloadable CSV tracker"
          >
            <ListTodo size={13} /> Notes to task tracker
          </button>
          <span style={{ fontSize: 11, color: 'var(--text-muted)', fontWeight: 600, marginLeft: 8 }}>Quick Cases:</span>
          {availableCases?.map((c) => (
            <button
              key={c.case_id}
              className="preset-chip"
              onClick={() => handleLoadCase(c.case_id)}
            >
              {c.title} ({c.file_count} files)
            </button>
          ))}
          {DEMO_CASES.map((demo) => (
            <button
              key={demo.id}
              type="button"
              className="preset-chip"
              onClick={() => handleLoadDemo(demo)}
              title={demo.requiresInternet
                ? 'Loads a research prompt and requests permission before searching'
                : 'Loads an example prompt into Dynamic mode'}
            >
              {demo.label}
            </button>
          ))}
          {internetApproved && (
            <button
              className="preset-chip"
              onClick={() => {
                window.sessionStorage.removeItem('denni-internet-approved');
                setInternetApproved(false);
              }}
            >
              Web access approved · Revoke
            </button>
          )}
          {messages.length > 0 && (
            <button
              className="preset-chip"
              onClick={() => {
                if (window.confirm('Clear saved conversation history from this browser?')) {
                  onClearHistory?.();
                  setPendingResearch(null);
                  setResumeContext(null);
                }
              }}
            >
              Clear history
            </button>
          )}
        </div>

        <div className="chat-input-card">
          {/* Attachment Preview Strip */}
          {attachments.length > 0 && (
            <div className="attachments-preview-strip">
              {attachments.map((att, i) => (
                <div key={i} className="attachment-chip">
                  {att.preview ? (
                    <img src={att.preview} alt={att.name} className="attachment-thumb" />
                  ) : (
                    <Paperclip size={14} color="var(--accent-cyan)" />
                  )}
                  <span className="attachment-name">{att.name}</span>
                  <button className="attachment-remove" onClick={() => removeAttachment(i)}>
                    <X size={12} />
                  </button>
                </div>
              ))}
            </div>
          )}

          {/* Main Input Row */}
          <div className="input-main-row">
            <textarea
              className="chat-textarea"
              placeholder={canAmendActiveRun
                ? 'Add or change a requirement for this run...'
                : selectedAction === 'task_tracker'
                  ? 'Paste task notes or a list of follow-up actions...'
                  : selectedAction === 'csv_workbook'
                    ? 'Attach a CSV, then send to build an Excel summary...'
                    : selectedAction === 'extract_text'
                      ? 'Attach a PDF, DOCX, or TXT file, then send to extract its text...'
                      : 'Tell me what you want to change or ask a question...'}
              value={inputText}
              onChange={(e) => setInputText(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter' && !e.shiftKey) {
                  e.preventDefault();
                  handleSubmit();
                }
              }}
              rows={1}
            />
          </div>

          {/* Tools & Submit Row */}
          <div className="input-actions-row">
            <div className="input-left-tools">
              {/* Image Input */}
              <button 
                type="button" 
                className="tool-action-btn"
                onClick={() => imageInputRef.current?.click()}
                title="Attach Image (.png, .jpg, .webp)"
              >
                <ImageIcon size={14} /> Attach Image
              </button>
              <input 
                type="file" 
                ref={imageInputRef} 
                style={{ display: 'none' }} 
                accept="image/*" 
                multiple
                onChange={(e) => handleFileUpload(e, true)}
              />

              {/* Document / Any File Input */}
              <button 
                type="button" 
                className="tool-action-btn"
                onClick={() => fileInputRef.current?.click()}
                title="Attach Documents (.pdf, .docx, .xlsx, .csv, .md, .txt)"
              >
                <Paperclip size={14} /> Attach Documents
              </button>
              <input 
                type="file" 
                ref={fileInputRef} 
                style={{ display: 'none' }} 
                multiple
                onChange={(e) => handleFileUpload(e, false)}
              />

              {uploadingFiles && (
                <span style={{ fontSize: 11, color: 'var(--accent-cyan)' }}>Uploading files...</span>
              )}
            </div>

            <button 
              className="send-btn" 
              onClick={handleSubmit}
              disabled={
                (!canAmendActiveRun && (isWorkflowLoading || isConversationLoading)) ||
                isAmendingRun ||
                (canAmendActiveRun ? !inputText.trim() : (!inputText.trim() && attachments.length === 0))
              }
            >
              {isAmendingRun ? (
                <>
                  <div className="status-dot spinning" />
                  <span>Queuing...</span>
                </>
              ) : (
                <>
                  <span>{canAmendActiveRun ? 'Update Team' : (isWorkflowLoading || isConversationLoading ? (isConversationLoading ? 'Thinking...' : 'Orchestrating...') : 'Send')}</span>
                  <Send size={14} />
                </>
              )}
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
