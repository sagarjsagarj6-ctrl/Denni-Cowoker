import React, { useEffect, useState } from 'react';
import { 
  Sparkles, 
  Brain, 
  Cpu, 
  CheckCircle2, 
  AlertTriangle, 
  ShieldCheck, 
  Maximize2, 
  Minimize2, 
  X, 
  Database,
  Search,
  FileCheck,
  GitBranch,
  Activity,
  ArrowRight,
  Clock3,
  Download,
  Network,
  UserRound,
  Wrench,
  CircleDot,
  ListFilter,
  FileText,
  Pause,
  Play,
  Ban,
} from 'lucide-react';

export default function WorkflowVisualizer({ 
  isOpen, 
  onClose, 
  activeRun, 
  runProgress,
  runEvents = [],
  eventFeedStatus = 'idle',
  isWorkflowLoading, 
  attachedFiles,
  onRunControl,
  runHistory = [],
  isRunHistoryLoading = false,
  runHistoryError = '',
  onSelectRun,
}) {
  const [activeTab, setActiveTab] = useState(() => {
    try {
      const saved = window.localStorage.getItem('denni-workflow-tab');
      return ['workspace', 'pipeline', 'thinking', 'assignment', 'results', 'evaluation']
        .includes(saved) ? saved : 'workspace';
    } catch (error) {
      console.warn('Failed to restore workflow panel tab:', error);
      return 'workspace';
    }
  });
  const [isExpanded, setIsExpanded] = useState(false);
  const [selectedAgentId, setSelectedAgentId] = useState(null);
  const [selectedTaskId, setSelectedTaskId] = useState(null);
  const [eventFilter, setEventFilter] = useState('all');
  const [expandedEventId, setExpandedEventId] = useState(null);
  const [metricClock, setMetricClock] = useState(() => Date.now());
  const [pendingRunControl, setPendingRunControl] = useState(null);
  const [runControlMessage, setRunControlMessage] = useState('');

  useEffect(() => {
    try {
      window.localStorage.setItem('denni-workflow-tab', activeTab);
    } catch (error) {
      console.warn('Failed to save workflow panel tab:', error);
    }
  }, [activeTab]);

  // Extract run details if present
  const run = activeRun?.run;
  const team = activeRun?.team;
  const plan = team?.plan;
  const taskResults = run?.task_results || [];
  const decision = run?.decision;
  const verification = run?.verification;
  const progressEvents = runProgress?.progress || run?.progress || [];
  const latestEvent = runEvents[runEvents.length - 1];
  const latestProgress = progressEvents[progressEvents.length - 1];
  const stageStatus = (stage) => {
    const stageEvents = runEvents.filter((event) => event.stage === stage
      && event.status
      && (event.event_type.startsWith('stage.') || ['run.accepted', 'run.resumed'].includes(event.event_type)));
    const latest = stageEvents[stageEvents.length - 1]
      || [...progressEvents].reverse().find((event) => event.stage === stage);
    if (!latest) {
      return run?.status === 'completed' ? 'completed' : 'pending';
    }
    if (latest.status === 'update' || latest.status === 'accepted') return 'active';
    return latest.status;
  };
  const statusClass = (status) => status === 'failed' ? 'failed' : status;

  const isInputDone = stageStatus('input') === 'completed';
  const isNormalizationDone = stageStatus('normalization') === 'completed';
  const isMasterDone = stageStatus('planning') === 'completed';
  const isAssignDone = stageStatus('assignment') === 'completed';
  const isExecDone = stageStatus('execution') === 'completed';
  const isEvalDone = stageStatus('verification') === 'completed';
  const isInputActive = stageStatus('input') === 'active';
  const isNormalizationActive = stageStatus('normalization') === 'active';
  const isMasterActive = stageStatus('planning') === 'active';
  const isAssignActive = stageStatus('assignment') === 'active';
  const isExecActive = stageStatus('execution') === 'active';
  const isEvalActive = stageStatus('verification') === 'active';
  const isOutputActive = stageStatus('synthesis') === 'active';
  const agentsCount = plan?.agents?.length || 0;
  const thinkingText = latestEvent?.message
    || (eventFeedStatus === 'disconnected'
      ? 'The event connection is unavailable. Retrying the backend feed.'
      : run
        ? 'No orchestration events are available for this run.'
        : 'Submit a task to see real orchestration activity.');
  const pipelineStatus = runProgress?.status || run?.status;
  const runCanPause = pipelineStatus === 'executing';
  const runIsPaused = pipelineStatus === 'paused';
  const showRunControls = runCanPause || runIsPaused;
  const pipelineLabel = eventFeedStatus === 'disconnected'
    ? 'Event feed reconnecting'
    : eventFeedStatus === 'polling'
      ? 'Polling fallback'
    : pipelineStatus === 'paused'
      ? 'Run paused'
    : isWorkflowLoading
    ? eventFeedStatus === 'live' ? 'Live orchestration' : 'Connecting to live events'
    : pipelineStatus === 'failed'
      ? 'Run failed'
      : pipelineStatus === 'cancelled'
        ? 'Run cancelled'
      : pipelineStatus === 'completed'
        ? 'Case complete'
        : 'Pipeline Ready';
  const taskStatus = (task) => {
    const result = taskResults.find((item) => item.task_id === task.task_id);
    if (result?.status === 'failed') return 'failed';
    if (['succeeded', 'completed'].includes(result?.status)) return 'completed';
    const latest = [...runEvents].reverse().find((event) => event.task_id === task.task_id);
    if (latest?.event_type === 'task.failed') return 'failed';
    if (latest?.event_type === 'task.completed' || latest?.status === 'succeeded') return 'completed';
    if (latest?.event_type === 'task.started') return 'active';
    if (latest?.event_type === 'task.checkpointed' && latest.status === 'failed') return 'failed';
    if (latest?.event_type === 'task.checkpointed' && latest.status === 'succeeded') return 'completed';
    return 'pending';
  };
  const agents = plan?.agents || [];
  const tasks = plan?.tasks || [];
  const registryCostEstimates = new Map(
    (plan?.registry_cost_estimates || []).map((estimate) => [estimate.agent_id, estimate]),
  );
  const agentHandoffs = runEvents.filter((event) => event.event_type === 'agent.handoff');
  const agentLabel = (agentId) => agents.find((agent) => agent.agent_id === agentId)?.role.replaceAll('_', ' ') || agentId || 'Unknown agent';
  const selectedAgent = agents.find((agent) => agent.agent_id === selectedAgentId) || agents[0] || null;
  const selectedAgentTasks = selectedAgent
    ? tasks.filter((task) => task.agent_id === selectedAgent.agent_id)
    : [];
  const selectedTask = tasks.find((task) => task.task_id === selectedTaskId) || null;
  const selectedAgentResults = selectedAgent
    ? taskResults.filter((result) => result.agent_id === selectedAgent.agent_id)
    : [];
  const selectedAgentEvents = selectedAgent
    ? runEvents.filter((event) => event.agent_id === selectedAgent.agent_id
      || event.recipient_agent_id === selectedAgent.agent_id)
    : [];
  const requirementIds = new Set(tasks.flatMap((task) => task.capability_requirement_ids || []));
  const requirements = plan?.capability_requirements?.requirements || [];
  const semanticMatchesByRequirement = new Map(
    (plan?.semantic_matches || []).map((match) => [match.requirement_id, match]),
  );
  const registryResult = [...runEvents].reverse().find((event) => event.event_type === 'registry.search_completed');
  const registryScan = [...runEvents].reverse().find((event) => event.event_type === 'registry.search_started');
  const taskLayers = (() => {
    const byId = new Map(tasks.map((task) => [task.task_id, task]));
    const depthById = new Map();
    const getDepth = (taskId, visiting = new Set()) => {
      if (depthById.has(taskId)) return depthById.get(taskId);
      if (visiting.has(taskId)) return 0;
      const task = byId.get(taskId);
      if (!task) return 0;
      const nextVisiting = new Set(visiting).add(taskId);
      const depth = task.depends_on?.length
        ? Math.max(...task.depends_on.map((dependency) => getDepth(dependency, nextVisiting))) + 1
        : 0;
      depthById.set(taskId, depth);
      return depth;
    };
    tasks.forEach((task) => getDepth(task.task_id));
    const layers = [];
    tasks.forEach((task) => {
      const layer = depthById.get(task.task_id) || 0;
      layers[layer] ||= [];
      layers[layer].push(task);
    });
    return layers;
  })();
  const eventKind = (event) => event.task_id || event.agent_id ? 'work' : 'system';
  const filteredEvents = eventFilter === 'all'
    ? runEvents
    : runEvents.filter((event) => eventFilter === 'failures'
      ? event.status === 'failed' || event.event_type.includes('failed')
      : eventFilter === 'work' ? eventKind(event) === 'work' : eventKind(event) === 'system');
  const elapsedSeconds = run?.started_at && run.completed_at
    ? Math.max(0, Math.round((Date.parse(run.completed_at) - Date.parse(run.started_at)) / 1000))
    : run?.started_at
      ? Math.max(0, Math.round((metricClock - Date.parse(run.started_at)) / 1000))
      : null;
  const reusedAgents = new Set(
    runEvents
      .filter((event) => event.event_type === 'agent.retrieved' && event.agent_id)
      .map((event) => event.agent_id)
  ).size;
  const createdAgents = new Set(
    runEvents
      .filter((event) => event.event_type === 'agent.created' && event.agent_id)
      .map((event) => event.agent_id)
  ).size;
  const recordedRetries = taskResults.reduce((sum, result) => sum + (result.retry_count || 0), 0);
  const completedTaskDurations = taskResults
    .filter((result) => result.status === 'succeeded' && result.started_at && result.completed_at)
    .map((result) => Math.max(0, Date.parse(result.completed_at) - Date.parse(result.started_at)))
    .filter(Number.isFinite);
  const averageTaskSeconds = completedTaskDurations.length
    ? Math.round(completedTaskDurations.reduce((sum, duration) => sum + duration, 0) / completedTaskDurations.length / 1000)
    : null;

  useEffect(() => {
    if (!run?.started_at || run.completed_at) return undefined;
    const initialTick = window.setTimeout(() => setMetricClock(Date.now()), 0);
    const timer = window.setInterval(() => setMetricClock(Date.now()), 1000);
    return () => {
      window.clearTimeout(initialTick);
      window.clearInterval(timer);
    };
  }, [run?.run_id, run?.started_at, run?.completed_at]);

  if (!isOpen) return null;

  const handleRunControl = async (action) => {
    if (!onRunControl || pendingRunControl) return;
    setPendingRunControl(action);
    setRunControlMessage('');
    try {
      const response = await onRunControl(action);
      setRunControlMessage(response.status.replaceAll('_', ' '));
    } catch (error) {
      setRunControlMessage(error.message || 'Run control request failed.');
    } finally {
      setPendingRunControl(null);
    }
  };

  const exportResult = () => {
    if (!run || !decision) return;
    const payload = {
      run_id: run.run_id,
      status: run.status,
      decision,
      verification,
      task_results: taskResults,
      usage: {
        provider_response_calls: run.provider_response_calls,
        reported_token_calls: run.reported_token_calls,
        prompt_tokens: run.provider_prompt_tokens,
        completion_tokens: run.provider_completion_tokens,
        total_tokens: run.provider_total_tokens,
        reported_cost_calls: run.reported_cost_calls,
        provider_reported_cost_usd: run.provider_reported_cost_usd,
        estimated_cost_usd: run.estimated_cost_usd,
        estimated_input_rate_per_million_usd: run.estimated_input_rate_per_million_usd,
        estimated_output_rate_per_million_usd: run.estimated_output_rate_per_million_usd,
      },
    };
    const blob = new Blob([JSON.stringify(payload, null, 2)], { type: 'application/json' });
    const url = URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.href = url;
    link.download = `case-result-${run.run_id}.json`;
    link.click();
    URL.revokeObjectURL(url);
  };

  return (
    <aside className={`right-panel ${isExpanded ? 'expanded' : ''}`}>
      {/* Header */}
      <div className="right-panel-header">
        <div className="workflow-header-title">
          <div className="workflow-pulse-icon">
            <Sparkles size={16} />
          </div>
          <div>
            <div className="workflow-title-text">Autonomous Workflow Engine</div>
            <div style={{ fontSize: 11, color: isWorkflowLoading ? 'var(--accent-primary)' : pipelineStatus === 'failed' ? 'var(--accent-rose)' : 'var(--accent-emerald)', display: 'flex', alignItems: 'center', gap: 6 }}>
              <span className={`status-dot ${isWorkflowLoading ? 'spinning' : pipelineStatus === 'failed' ? 'warning' : ''}`} />
              <span>{pipelineLabel}</span>
            </div>
          </div>
        </div>

        <div className="workflow-controls">
          <button 
            className="icon-btn" 
            onClick={() => setIsExpanded(!isExpanded)}
            title={isExpanded ? "Collapse width" : "Expand width"}
          >
            {isExpanded ? <Minimize2 size={14} /> : <Maximize2 size={14} />}
          </button>
          <button className="icon-btn" onClick={onClose} title="Close panel">
            <X size={14} />
          </button>
        </div>
      </div>

      {showRunControls && (
        <div className="run-control-bar">
          <span className="run-control-status">
            {runIsPaused
              ? 'Paused at a task boundary'
              : runControlMessage || 'Controls take effect after current tasks checkpoint'}
          </span>
          {runCanPause ? (
            <button
              className="run-control-btn"
              onClick={() => void handleRunControl('pause')}
              disabled={Boolean(pendingRunControl)}
            >
              <Pause size={14} /> {pendingRunControl === 'pause' ? 'Pausing…' : 'Pause'}
            </button>
          ) : (
            <button
              className="run-control-btn"
              onClick={() => void handleRunControl('resume')}
              disabled={Boolean(pendingRunControl)}
            >
              <Play size={14} /> {pendingRunControl === 'resume' ? 'Resuming…' : 'Resume'}
            </button>
          )}
          <button
            className="run-control-btn danger"
            onClick={() => void handleRunControl('cancel')}
            disabled={Boolean(pendingRunControl)}
          >
            <Ban size={14} /> {pendingRunControl === 'cancel' ? 'Cancelling…' : 'Cancel'}
          </button>
        </div>
      )}

      {runHistory.length > 0 && (
        <div className="run-history-toolbar">
          <label htmlFor="run-history-select">Previous executions</label>
          <div className="run-history-select-wrap">
            <select
              id="run-history-select"
              value={run?.run_id || runProgress?.run_id || ''}
              onChange={(event) => void onSelectRun?.(event.target.value)}
              disabled={isRunHistoryLoading}
            >
              {runHistory.map((historyRun) => (
                <option key={historyRun.run_id} value={historyRun.run_id}>
                  {(historyRun.started_at || '').slice(0, 16).replace('T', ' ') || 'Execution'}
                  {' · '}{historyRun.status}
                  {' · '}{historyRun.run_id.slice(-8)}
                </option>
              ))}
            </select>
            {isRunHistoryLoading && <span className="run-history-loading">Loading…</span>}
          </div>
          {runHistoryError
            ? <span className="run-history-error" role="alert">{runHistoryError}</span>
            : <span className="run-history-help">Load a saved run’s timeline, team, and results.</span>}
        </div>
      )}

      {/* Tabs */}
      <div style={{ padding: '12px 20px 0' }}>
        <div className="workflow-tabs-strip">
          <button
            className={`workflow-tab-btn ${activeTab === 'workspace' ? 'active' : ''}`}
            onClick={() => setActiveTab('workspace')}
          >
            Workspace
          </button>
          <button
            className={`workflow-tab-btn ${activeTab === 'pipeline' ? 'active' : ''}`}
            onClick={() => setActiveTab('pipeline')}
          >
            Stages
          </button>
          <button
            className={`workflow-tab-btn ${activeTab === 'thinking' ? 'active' : ''}`}
            onClick={() => setActiveTab('thinking')}
          >
            Activity
          </button>
          <button
            className={`workflow-tab-btn ${activeTab === 'assignment' ? 'active' : ''}`}
            onClick={() => setActiveTab('assignment')}
          >
            Agents
          </button>
          <button
            className={`workflow-tab-btn ${activeTab === 'results' ? 'active' : ''}`}
            onClick={() => setActiveTab('results')}
          >
            Results
          </button>
          <button
            className={`workflow-tab-btn ${activeTab === 'evaluation' ? 'active' : ''}`}
            onClick={() => setActiveTab('evaluation')}
          >
            Evaluation
          </button>
          <button
            className={`workflow-tab-btn ${activeTab === 'evaluation' ? 'active' : ''}`}
            onClick={() => setActiveTab('evaluation')}
          >
            Cross-Evaluation
          </button>
        </div>
      </div>

      {/* Body */}
      <div className="right-panel-body">
        {/* Live progress summaries fetched from the active backend run. */}
        <div className="master-thought-box">
          <div className="thought-header">
            <div className="thought-title-row">
              <Brain size={16} color="var(--accent-primary)" />
              <span>Live Orchestration Activity</span>
            </div>
            {(eventFeedStatus === 'live' || eventFeedStatus === 'polling') && isWorkflowLoading && (
              <span className={`step-status-chip ${eventFeedStatus === 'polling' ? 'polling' : 'active'}`} style={{ fontSize: 10 }}>
                {eventFeedStatus === 'polling' ? 'Polling' : 'Live'}
              </span>
            )}
          </div>
          <div className="thought-stream-content live-activity-message" key={latestProgress?.sequence || 'idle'} aria-live="polite">
            {thinkingText}
          </div>
          {latestEvent && (
            <div className="live-activity-meta">
              <span>{latestEvent.event_type.replaceAll('.', ' ')}</span>
              <time dateTime={latestEvent.timestamp}>
                {new Date(latestEvent.timestamp).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' })}
              </time>
            </div>
          )}
        </div>

        {/* TAB 0: INTERACTIVE AGENT WORKSPACE */}
        {activeTab === 'workspace' && (
          plan ? (
            <div className="agent-workspace">
              <section className="workspace-metric-grid" aria-label="Run metrics">
                <div className="workspace-metric"><span>Team</span><strong>{agentsCount}</strong><small>planned agents</small></div>
                <div className="workspace-metric"><span>Tasks</span><strong>{tasks.length}</strong><small>{tasks.filter((task) => taskStatus(task) === 'completed').length} completed</small></div>
                <div className="workspace-metric"><span>Coverage</span><strong>{requirements.length ? `${requirementIds.size}/${requirements.length}` : '—'}</strong><small>planned capabilities</small></div>
                <div className="workspace-metric"><span>Elapsed</span><strong>{elapsedSeconds === null ? '—' : `${elapsedSeconds}s`}</strong><small>{run?.model_calls ?? '—'} model calls</small></div>
                  <div className="workspace-metric"><span>Execution mode</span><strong>{plan?.orchestration_mode === 'single_agent' ? 'Single agent' : 'Supervisor team'}</strong><small>selected for this run</small></div>
              </section>

              <section className="workspace-section">
                <div className="workspace-section-heading">
                  <div><Network size={15} /><h3>Orchestration map</h3></div>
                  <span className={`workspace-feed-state ${eventFeedStatus}`}>{eventFeedStatus === 'live' ? 'Live events' : eventFeedStatus === 'polling' ? 'Polling fallback' : eventFeedStatus === 'disconnected' ? 'Reconnecting' : run ? 'Run history' : 'Waiting'}</span>
                </div>
                <div className="orchestration-map">
                  <div className={`orchestration-node master ${stageStatus('planning')}`}>
                    <Brain size={17} />
                    <div><strong>Master Agent</strong><span>{stageStatus('planning') === 'pending' ? 'Waiting for request' : `Requirement analysis · ${stageStatus('planning')}`}</span></div>
                  </div>
                  <ArrowRight className="orchestration-arrow" size={19} />
                  <div className={`orchestration-node builder ${stageStatus('assignment')}`}>
                    <GitBranch size={17} />
                    <div><strong>Team & task planner</strong><span>{agentsCount} agents · {tasks.length} tasks</span></div>
                  </div>
                </div>
                <div className="agent-topology-grid">
                  {agents.map((agent) => {
                    const agentTasks = tasks.filter((task) => task.agent_id === agent.agent_id);
                    const agentStates = agentTasks.map(taskStatus);
                    const state = agentStates.includes('failed') ? 'failed'
                      : agentStates.includes('active') ? 'active'
                        : agentStates.length > 0 && agentStates.every((value) => value === 'completed') ? 'completed' : 'pending';
                    const origin = runEvents.find((event) => event.agent_id === agent.agent_id && ['agent.retrieved', 'agent.created', 'agent.replacement_assigned'].includes(event.event_type));
                    const originLabel = origin?.event_type === 'agent.retrieved' ? 'Reused'
                      : origin?.event_type === 'agent.created' ? origin.data?.registered_count ? 'New · registered' : 'New · run-scoped'
                        : origin?.event_type === 'agent.replacement_assigned' ? 'Replacement'
                          : 'Origin not recorded';
                    const originClass = origin?.event_type === 'agent.created' ? 'created'
                      : origin?.event_type === 'agent.retrieved' ? 'retrieved' : 'unknown';
                    return (
                      <button
                        type="button"
                        key={agent.agent_id}
                        className={`agent-topology-card ${state} ${selectedAgent?.agent_id === agent.agent_id ? 'selected' : ''}`}
                        onClick={() => { setSelectedAgentId(agent.agent_id); setSelectedTaskId(null); }}
                      >
                        <div className="agent-topology-card-heading"><span className="agent-status-mark"><CircleDot size={13} /></span><strong>{agent.role.replaceAll('_', ' ')}</strong><span className={`origin-badge ${originClass}`}>{originLabel}</span></div>
                        <span className="agent-topology-id">{agent.agent_id}</span>
                        <span className="agent-topology-task">{agentTasks.length ? agentTasks.map((task) => task.title).join(', ') : 'No task assigned'}</span>
                        {registryCostEstimates.has(agent.agent_id) && (
                          <span className="agent-cost-estimate">
                            Historical estimate · ${registryCostEstimates.get(agent.agent_id).estimated_cost_usd.toFixed(6)} / task
                            {' · '}{registryCostEstimates.get(agent.agent_id).token_usage_attempt_count} measured
                          </span>
                        )}
                      </button>
                    );
                  })}
                </div>
                {agentHandoffs.length > 0 && (
                  <div className="agent-handoff-list" aria-label="Structured agent handoffs">
                    <div className="agent-handoff-heading"><strong>Structured handoffs</strong><span>{agentHandoffs.length} recorded</span></div>
                    {agentHandoffs.slice(-8).reverse().map((handoff) => {
                      const receivingTask = tasks.find((task) => task.task_id === handoff.task_id);
                      return (
                        <div className="agent-handoff-row" key={handoff.event_id}>
                          <span>{agentLabel(handoff.agent_id)}</span>
                          <ArrowRight size={13} aria-hidden="true" />
                          <span>{agentLabel(handoff.recipient_agent_id)}</span>
                          <small>{receivingTask?.title || handoff.task_id || 'Dependent task'} · {handoff.data?.finding_count ?? 0} findings · {handoff.data?.risk_count ?? 0} risks</small>
                        </div>
                      );
                    })}
                  </div>
                )}
              </section>

              <section className="workspace-section">
                <div className="workspace-section-heading">
                  <div><Brain size={15} /><h3>Capability requirements</h3></div>
                  {plan.capability_fingerprint?.digest && <span className="fingerprint-pill" title={plan.capability_fingerprint.digest}>SHA-256 · {plan.capability_fingerprint.digest.slice(0, 12)}…</span>}
                </div>
                {requirements.length > 0 ? <div className="requirement-list">{requirements.map((requirement) => {
                  const semanticMatch = semanticMatchesByRequirement.get(requirement.requirement_id);
                  return <article key={requirement.requirement_id}>
                    <div><strong>{requirement.capability.key.replaceAll('_', ' ')}</strong><span className={requirement.mandatory ? 'mandatory' : 'optional'}>{requirement.mandatory ? 'Mandatory' : 'Optional'}</span></div>
                    <small>{requirement.requirement_id}</small>
                    {requirement.capability.description && <p>{requirement.capability.description}</p>}
                    {semanticMatch && <small className="semantic-match-chip">Semantic candidate · {Math.round(semanticMatch.confidence * 100)}% model confidence · {semanticMatch.agent_capability_key.replaceAll('_', ' ')} on {semanticMatch.agent_id}</small>}
                    {requirement.depends_on?.length > 0 && <small>Depends on: {requirement.depends_on.join(', ')}</small>}
                  </article>;
                })}</div> : <p className="workspace-no-events">The validated capability details are not present in this run plan.</p>}
                <div className="registry-outcome-row"><strong>Registry search</strong>{registryResult ? <><span>{registryScan?.data.scanned_agents ?? '—'} scanned</span><span>{registryResult.data.available_agents ?? '—'} eligible</span><span>{registryResult.data.exact_match_count ?? 0} exact match</span><span>{registryResult.data.semantic_candidate_count ?? 0} semantic candidates</span><span>{registryResult.data.semantic_match_count ?? 0} semantic matches</span><span>{registryResult.data.partial_match_count ?? 0} partial coverage selection</span><span>{registryResult.data.reused_count ?? '—'} reused</span><span>{registryResult.data.created_count ?? '—'} new agents</span>{registryResult.data.registry_duration_ms != null && <span>matching + selection · {registryResult.data.registry_duration_ms} ms</span>}<span>{registryScan?.data.lifecycle_excluded_count ?? 0} excluded by lifecycle</span><span>{registryScan?.data.model_mismatch_count ?? 0} excluded by model route</span><span>{registryScan?.data.no_capability_overlap_count ?? 0} with no capability overlap</span><span>{registryScan?.data.tool_gap_candidate_count ?? 0} with tool gaps</span>{registryResult.data.semantic_search_error_count > 0 && <span>semantic reranking unavailable; safe new-agent fallback used</span>}</> : <span>No registry result event recorded</span>}</div>
              </section>

              <section className="workspace-section">
                <div className="workspace-section-heading">
                  <div><GitBranch size={15} /><h3>Task dependency graph</h3></div>
                  <span>{taskLayers.length} execution wave{taskLayers.length === 1 ? '' : 's'}</span>
                </div>
                <div className="dependency-graph" style={{ gridTemplateColumns: `repeat(${Math.max(1, taskLayers.length)}, minmax(190px, 1fr))` }}>
                  {taskLayers.map((layer, layerIndex) => (
                    <div className="dependency-layer" key={`layer-${layerIndex}`}>
                      <div className="dependency-layer-title">Wave {layerIndex + 1}<span>{layer.length} parallel task{layer.length === 1 ? '' : 's'}</span></div>
                      {layer.map((task) => {
                        const state = taskStatus(task);
                        return (
                          <article key={task.task_id} className={`dependency-node ${state} ${selectedTaskId === task.task_id ? 'selected' : ''}`}>
                            <button type="button" className="dependency-task-button" onClick={() => { setSelectedTaskId(task.task_id); setSelectedAgentId(task.agent_id); }}>
                              <span className={`step-status-chip ${state}`}>{state}</span>
                              <strong>{task.title}</strong>
                              <small>{agents.find((agent) => agent.agent_id === task.agent_id)?.role.replaceAll('_', ' ') || task.agent_id}</small>
                            </button>
                            {task.depends_on?.length > 0 && (
                              <div className="dependency-links">
                                <span>Depends on</span>
                                {task.depends_on.map((dependencyId) => {
                                  const dependency = tasks.find((item) => item.task_id === dependencyId);
                                  return <button type="button" key={dependencyId} onClick={() => { setSelectedTaskId(dependencyId); if (dependency) setSelectedAgentId(dependency.agent_id); }}><ArrowRight size={11} />{dependency?.title || dependencyId}</button>;
                                })}
                              </div>
                            )}
                          </article>
                        );
                      })}
                    </div>
                  ))}
                </div>
              </section>

              <section className="workspace-section inspector-section">
                <div className="workspace-section-heading">
                  <div><UserRound size={15} /><h3>{selectedTask ? 'Task inspector' : 'Agent inspector'}</h3></div>
                  {selectedTask && <button type="button" className="text-action" onClick={() => setSelectedTaskId(null)}>View agent</button>}
                </div>
                {selectedTask ? (() => {
                  const result = taskResults.find((item) => item.task_id === selectedTask.task_id);
                  return (
                    <div className="inspector-card">
                      <div className="inspector-title-row"><strong>{selectedTask.title}</strong><span className={`step-status-chip ${taskStatus(selectedTask)}`}>{taskStatus(selectedTask)}</span></div>
                      <p>{selectedTask.objective}</p>
                      <div className="inspector-meta-grid"><span>Task ID<strong>{selectedTask.task_id}</strong></span><span>Assigned agent<strong>{agents.find((agent) => agent.agent_id === selectedTask.agent_id)?.role.replaceAll('_', ' ') || selectedTask.agent_id}</strong></span><span>Retries allowed<strong>{selectedTask.max_retries}</strong></span><span>Priority<strong>{selectedTask.priority}</strong></span></div>
                      {selectedTask.depends_on?.length > 0 && <div className="inspector-capabilities"><strong>Dependencies</strong><div className="capability-chip-list">{selectedTask.depends_on.map((id) => <span key={id}>{tasks.find((task) => task.task_id === id)?.title || id}</span>)}</div></div>}
                      {result && <div className="inspector-output"><strong>Recorded output</strong><p>{result.summary || 'No summary was returned.'}</p>{result.findings?.length > 0 && <ul>{result.findings.map((finding, index) => <li key={`${index}-${finding}`}>{finding}</li>)}</ul>}</div>}
                    </div>
                  );
                })() : selectedAgent ? (
                  <div className="inspector-card">
                    <div className="inspector-title-row"><div><strong>{selectedAgent.role.replaceAll('_', ' ')}</strong><small>{selectedAgent.agent_id}</small></div><span className={`step-status-chip ${selectedAgentTasks.some((task) => taskStatus(task) === 'active') ? 'active' : selectedAgentResults.some((result) => result.status === 'failed') ? 'failed' : selectedAgentResults.length ? 'completed' : 'pending'}`}>{selectedAgentTasks.some((task) => taskStatus(task) === 'active') ? 'running' : selectedAgentResults.some((result) => result.status === 'failed') ? 'failed' : selectedAgentResults.length ? 'completed' : 'assigned'}</span></div>
                    <div className="inspector-meta-grid"><span>Capability fingerprint<strong title={selectedAgent.identity?.capability_fingerprint?.digest || 'Not recorded'}>{selectedAgent.identity?.capability_fingerprint?.digest ? `${selectedAgent.identity.capability_fingerprint.digest.slice(0, 16)}…` : 'Not recorded'}</strong></span><span>Configuration version<strong>{selectedAgent.identity?.version ? `v${selectedAgent.identity.version}` : 'Run-scoped'}</strong></span><span>Registry status<strong>{selectedAgent.identity?.registry_ref ? 'Registered configuration' : 'Run-scoped only'}</strong></span><span>Model<strong>{selectedAgent.model_profile?.provider || '—'} / {selectedAgent.model_profile?.model || '—'}</strong></span><span>Execution limits<strong>{selectedAgent.resource_limits?.max_model_calls ?? '—'} model · {selectedAgent.resource_limits?.max_tool_calls ?? '—'} tool calls</strong></span></div>
                    <div className="inspector-capabilities"><strong>Capabilities</strong><div className="capability-chip-list">{selectedAgent.capabilities?.length ? selectedAgent.capabilities.map((capability) => <span key={capability.key} title={capability.description}>{capability.key.replaceAll('_', ' ')}</span>) : <span>None listed</span>}</div></div>
                    <div className="inspector-capabilities"><strong><Wrench size={13} /> Scoped tools</strong><div className="capability-chip-list">{selectedAgent.tool_ids?.length ? selectedAgent.tool_ids.map((tool) => <span key={tool}>{tool}</span>) : <span>No tools assigned</span>}</div></div>
                    <div className="inspector-output"><strong>Assigned work</strong>{selectedAgentTasks.length ? selectedAgentTasks.map((task) => {
                      const result = taskResults.find((item) => item.task_id === task.task_id);
                      return <div className="inspector-task-result" key={task.task_id}><span>{task.title} · {taskStatus(task)}</span>{result?.summary && <p>{result.summary}</p>}</div>;
                    }) : <p>No tasks are currently assigned to this agent.</p>}</div>
                    {selectedAgentEvents.length > 0 && <div className="inspector-event-history"><strong>Recorded execution history</strong>{selectedAgentEvents.slice(-5).reverse().map((event) => <div key={event.event_id}><time>{new Date(event.timestamp).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' })}</time><span>{event.message}</span></div>)}</div>}
                  </div>
                ) : <div className="live-activity-empty">Agent details will appear when the backend returns a team plan.</div>}
              </section>

              <section className="workspace-section workspace-recent-activity">
                <div className="workspace-section-heading"><div><Activity size={15} /><h3>Latest backend events</h3></div><button type="button" className="text-action" onClick={() => setActiveTab('thinking')}>View timeline</button></div>
                {runEvents.length > 0 ? runEvents.slice(-4).reverse().map((event) => <div className="workspace-event-row" key={event.event_id}><Clock3 size={13} /><time>{new Date(event.timestamp).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' })}</time><span>{event.message}</span></div>) : <p className="workspace-no-events">No backend events have been received for this run yet.</p>}
              </section>
            </div>
          ) : (
            <div className="workspace-empty-state">
              <div><Network size={22} /></div>
              <h3>{isWorkflowLoading ? 'Connecting to the active run' : 'Your agent workspace is ready'}</h3>
              <p>{isWorkflowLoading ? 'The team graph and task inspector will fill in when the backend publishes the validated plan.' : 'Submit a task in Chat mode, or choose Dynamic mode to open this live orchestration workspace.'}</p>
              {runEvents.length > 0 && <div className="workspace-event-row"><Activity size={13} /><span>{runEvents[runEvents.length - 1].message}</span></div>}
            </div>
          )
        )}

        {/* TAB 1: LIVE PIPELINE */}
        {activeTab === 'pipeline' && (
          <div className="workflow-timeline">
            {/* STAGE 1: Input & Envelope */}
            <div className={`timeline-step ${statusClass(stageStatus('input'))}`}>
              <div className="step-node-icon">
                <Database size={16} />
              </div>
              <div className="step-content">
                <div className="step-header">
                  <span className="step-title">Stage 1: Multimodal Input Ingestion</span>
                  <span className={`step-status-chip ${statusClass(stageStatus('input'))}`}>
                    {isInputDone ? 'Received' : isInputActive ? 'Receiving' : 'Waiting'}
                  </span>
                </div>
                <div className="step-description">
                  Normalizes user text prompt and attaches SHA-256 verified evidence files.
                </div>
                {attachedFiles?.length > 0 && (
                  <div style={{ fontSize: 11, color: 'var(--accent-cyan)' }}>
                    📎 {attachedFiles.length} file(s) attached and checksummed
                  </div>
                )}
              </div>
            </div>

            {/* STAGE 2: Evidence normalization */}
            <div className={`timeline-step ${statusClass(stageStatus('normalization'))}`}>
              <div className="step-node-icon">
                <Search size={16} />
              </div>
              <div className="step-content">
                <div className="step-header">
                  <span className="step-title">Stage 2: Evidence Preparation</span>
                  <span className={`step-status-chip ${statusClass(stageStatus('normalization'))}`}>
                    {isNormalizationDone ? 'Prepared' : isNormalizationActive ? 'Processing' : stageStatus('normalization') === 'failed' ? 'Failed' : 'Pending'}
                  </span>
                </div>
                <div className="step-description">
                  Extracts supported text and metadata from attached documents for the specialist team.
                </div>
              </div>
            </div>

            {/* STAGE 3: Master Agent Planning & Capability Discovery */}
            <div className={`timeline-step ${statusClass(stageStatus('planning'))}`}>
              <div className="step-node-icon">
                <Brain size={16} />
              </div>
              <div className="step-content">
                <div className="step-header">
                  <span className="step-title">Stage 3: Master Agent Capability Discovery</span>
                  <span className={`step-status-chip ${statusClass(stageStatus('planning'))}`}>
                    {isMasterDone ? `${agentsCount} Roles Chosen` : isMasterActive ? 'Discovering' : stageStatus('planning') === 'failed' ? 'Failed' : 'Pending'}
                  </span>
                </div>
                <div className="step-description">
                  Analyzes corpus signals to discover minimum sufficient specialist roles.
                </div>

                {/* Show chosen agents badges */}
                {plan?.agents?.length > 0 && (
                  <div className="agent-chips-grid">
                    {plan.agents.map((agent) => (
                      <span key={agent.agent_id} className="chosen-agent-pill">
                        <Cpu size={12} /> {agent.role.replace('_', ' ').toUpperCase()}
                      </span>
                    ))}
                  </div>
                )}
              </div>
            </div>

            {/* STAGE 4: Task Assignment */}
            <div className={`timeline-step ${statusClass(stageStatus('assignment'))}`}>
              <div className="step-node-icon">
                <GitBranch size={16} />
              </div>
              <div className="step-content">
                <div className="step-header">
                  <span className="step-title">Stage 4: Dynamic Task Assignment</span>
                  <span className={`step-status-chip ${statusClass(stageStatus('assignment'))}`}>
                    {isAssignDone ? `${plan?.tasks?.length || 0} Tasks Scheduled` : isAssignActive ? 'Assigning' : stageStatus('assignment') === 'failed' ? 'Failed' : 'Pending'}
                  </span>
                </div>
                <div className="step-description">
                  Constructs bounded DAG, schedules wave concurrency, and allocates read-only tool permissions.
                </div>
              </div>
            </div>

            {/* STAGE 5: Task Execution */}
            <div className={`timeline-step ${statusClass(stageStatus('execution'))}`}>
              <div className="step-node-icon">
                <Cpu size={16} />
              </div>
              <div className="step-content">
                <div className="step-header">
                  <span className="step-title">Stage 5: Specialist Execution</span>
                  <span className={`step-status-chip ${statusClass(stageStatus('execution'))}`}>
                    {isExecDone ? `${taskResults.length} Completed` : isExecActive ? 'Working' : stageStatus('execution') === 'failed' ? 'Failed' : 'Pending'}
                  </span>
                </div>
                <div className="step-description">
                  Specialist agents analyze scoped evidence, record findings, extract risks, and cite evidence IDs.
                </div>
                {taskResults.length > 0 && (
                  <div style={{ display: 'flex', gap: 10, fontSize: 11, color: 'var(--text-muted)' }}>
                    <span>Model Calls: {run?.model_calls || 0}</span>
                    <span>Tool Calls: {run?.tool_calls || 0}</span>
                  </div>
                )}
              </div>
            </div>

            {/* STAGE 6: Cross-Evaluation & Contradiction Scan */}
            <div className={`timeline-step ${statusClass(stageStatus('verification'))}`}>
              <div className="step-node-icon">
                <ShieldCheck size={16} />
              </div>
              <div className="step-content">
                <div className="step-header">
                  <span className="step-title">Stage 6: Cross-Evaluation & Contradictions</span>
                  <span className={`step-status-chip ${statusClass(stageStatus('verification'))}`}>
                    {isEvalDone ? (verification?.passed ? 'Gates Verified' : 'Checks Complete') : isEvalActive ? 'Checking' : stageStatus('verification') === 'failed' ? 'Failed' : 'Pending'}
                  </span>
                </div>
                <div className="step-description">
                  Evaluates specialist outputs one against another to surface claim conflicts, test gaps, and risk boundaries.
                </div>
                {verification && (
                  <div style={{ fontSize: 11, color: 'var(--accent-emerald)', fontWeight: 600 }}>
                    Gate Score: {Math.round(verification.score * 100)}% ({verification.contradictions.length} contradictions checked)
                  </div>
                )}
              </div>
            </div>

            {/* STAGE 7: Final Synthesis & Decision */}
            <div className={`timeline-step ${statusClass(stageStatus('synthesis'))}`}>
              <div className="step-node-icon">
                <FileCheck size={16} />
              </div>
              <div className="step-content">
                <div className="step-header">
                  <span className="step-title">Stage 7: Output Response & Task Completion</span>
                  <span className={`step-status-chip ${statusClass(stageStatus('synthesis'))}`}>
                    {decision ? decision.outcome.toUpperCase() : isOutputActive ? 'Synthesizing' : stageStatus('synthesis') === 'failed' ? 'Failed' : 'Pending'}
                  </span>
                </div>
                <div className="step-description">
                  Compiles final structured decision, actionable conditions, test requirements, and issues resume token.
                </div>
              </div>
            </div>
          </div>
        )}

        {/* TAB 2: BACKEND EVENT TIMELINE */}
        {activeTab === 'thinking' && (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
            <div className="activity-feed-heading">
              <div><Activity size={15} /><strong>Orchestration event timeline</strong></div>
              <label><ListFilter size={14} /><select value={eventFilter} onChange={(event) => setEventFilter(event.target.value)} aria-label="Filter orchestration events">
                <option value="all">All events</option>
                <option value="system">Run and stage events</option>
                <option value="work">Agent and task events</option>
                <option value="failures">Failures</option>
              </select></label>
            </div>
            <p className="live-activity-note">
              Timestamped events persisted by the backend. Expand an item to inspect its safe operational metadata.
            </p>
            {filteredEvents.length > 0 ? (
              <div className="live-event-list" aria-live="polite" aria-relevant="additions">
                {[...filteredEvents].reverse().map((event) => {
                  const state = event.status === 'failed' || event.event_type.includes('failed') ? 'failed'
                    : ['active', 'update', 'accepted'].includes(event.status) ? 'active' : 'completed';
                  const isExpanded = expandedEventId === event.event_id;
                  return (
                  <article className={`live-event-item ${state}`} key={event.event_id}>
                    <div className="live-event-heading">
                      <span>{event.event_type.replaceAll('.', ' ')}</span>
                      <time dateTime={event.timestamp}>
                        {new Date(event.timestamp).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' })}
                      </time>
                    </div>
                    <p>{event.message}</p>
                    <button type="button" className="event-detail-toggle" aria-expanded={isExpanded} onClick={() => setExpandedEventId(isExpanded ? null : event.event_id)}>{isExpanded ? 'Hide event details' : 'Inspect event'}</button>
                    {isExpanded && <div className="event-technical-details"><span>Source: {event.source}</span><span>Sequence: {event.sequence}</span>{event.stage && <span>Stage: {event.stage}</span>}{event.task_id && <span>Task: {event.task_id}</span>}{event.agent_id && <span>Agent: {event.agent_id}</span>}{Object.keys(event.data || {}).length > 0 && <pre>{JSON.stringify(event.data, null, 2)}</pre>}</div>}
                  </article>
                );})}
              </div>
            ) : (
              <div className="live-activity-empty">
                {eventFeedStatus === 'disconnected'
                  ? 'The backend event feed is disconnected. The workspace is retrying automatically.'
                  : run ? 'No events match this filter for the selected run.'
                    : 'Start a case to see actual Master Agent and specialist operations.'}
              </div>
            )}
            {decision?.conditions?.length > 0 && (
              <div className="live-activity-conditions">
                <strong>Decision conditions</strong>
                <ul>
                  {decision.conditions.map((condition, index) => (
                    <li key={`${index}-${condition}`}>{condition}</li>
                  ))}
                </ul>
              </div>
            )}
          </div>
        )}

        {/* TAB 4: TASK ASSIGNMENTS */}
        {activeTab === 'assignment' && (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
            <div style={{ fontSize: 12, fontWeight: 700, color: 'var(--text-muted)', textTransform: 'uppercase' }}>
              Dynamic Task Allocation Matrix
            </div>

            {plan?.tasks?.map((task) => {
              const assignedAgent = plan.agents.find((a) => a.agent_id === task.agent_id);
              const result = taskResults.find((r) => r.task_id === task.task_id);
              const latestTaskUpdate = [...runEvents].reverse().find((event) => event.task_id === task.task_id);
              const taskState = taskStatus(task);
              return (
                <div key={task.task_id} className="task-assign-card" style={{ flexDirection: 'column', alignItems: 'flex-start', gap: 8 }}>
                  <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', width: '100%' }}>
                    <div style={{ fontWeight: 600, color: 'var(--text-primary)', fontSize: 13 }}>
                      {task.title}
                    </div>
                    <span className={`step-status-chip ${taskState}`}>
                      {taskState}
                    </span>
                  </div>

                  <div style={{ fontSize: 12, color: 'var(--text-secondary)' }}>
                    {task.objective}
                  </div>

                  <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', width: '100%', fontSize: 11, color: 'var(--text-muted)', paddingTop: 4, borderTop: '1px solid rgba(15,23,42,0.04)' }}>
                    <span>Agent: <strong style={{ color: 'var(--accent-primary)' }}>{assignedAgent?.role || task.agent_id}</strong></span>
                    <span>Tools: {assignedAgent?.tool_ids?.join(', ') || 'none'}</span>
                  </div>

                  <div className="task-event-provenance">Latest backend event: {latestTaskUpdate?.event_type || 'No task event recorded yet'}</div>

                  {result?.findings?.length > 0 && (
                    <div style={{ fontSize: 11, color: 'var(--text-muted)', background: 'var(--bg-secondary)', padding: '6px 8px', borderRadius: 6, width: '100%' }}>
                      <strong>Key Finding:</strong> {result.findings[0]}
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        )}

        {/* TAB 5: FINAL RESULTS */}
        {activeTab === 'results' && (
          <div className="run-results-view">
            {decision ? (
              <>
                <div className="results-heading-row"><div><FileText size={16} /><strong>Final case result</strong></div><button type="button" className="results-export-btn" onClick={exportResult}><Download size={14} />Export JSON</button></div>
                <section className="decision-summary-card">
                  <div><span>Outcome</span><strong>{decision.outcome.replaceAll('_', ' ')}</strong></div>
                  <div><span>Confidence</span><strong>{Math.round(decision.confidence * 100)}%</strong></div>
                  <p>{decision.rationale}</p>
                </section>
                <div className="workspace-metric-grid results-metrics">
                  <div className="workspace-metric"><span>Task completion</span><strong>{taskResults.filter((result) => result.status === 'succeeded').length}/{tasks.length}</strong><small>successful task results</small></div>
                  <div className="workspace-metric"><span>Failed tasks</span><strong>{taskResults.filter((result) => result.status === 'failed').length}</strong><small>recorded failures</small></div>
                  <div className="workspace-metric"><span>Recovery</span><strong>{run?.replacement_count ?? '—'}</strong><small>replacement agents</small></div>
                  <div className="workspace-metric"><span>Usage</span><strong>{run?.model_calls ?? '—'} / {run?.tool_calls ?? '—'}</strong><small>model / tool calls</small></div>
                  <div className="workspace-metric"><span>Provider tokens</span><strong>{run?.provider_total_tokens ?? '—'}</strong><small>{run?.reported_token_calls ? `${run.reported_token_calls}/${run.provider_response_calls} responses · prompt ${run.provider_prompt_tokens ?? '—'} · completion ${run.provider_completion_tokens ?? '—'}` : 'not reported by provider'}</small></div>
                  <div className="workspace-metric"><span>Provider cost</span><strong>{run?.provider_reported_cost_usd == null ? '—' : `$${run.provider_reported_cost_usd.toFixed(6)}`}</strong><small>{run?.reported_cost_calls ? `${run.reported_cost_calls}/${run.provider_response_calls} responses · provider reported` : 'not reported by provider'}</small></div>
                  <div className="workspace-metric"><span>Estimated cost</span><strong>{run?.estimated_cost_usd == null ? '—' : `$${run.estimated_cost_usd.toFixed(8)}`}</strong><small>{run?.estimated_cost_usd == null ? 'configure both rates and report token counts' : `input $${run.estimated_input_rate_per_million_usd.toFixed(4)}/M · output $${run.estimated_output_rate_per_million_usd.toFixed(4)}/M`}</small></div>
                  <div className="workspace-metric"><span>Agent selection</span><strong>{reusedAgents} / {createdAgents}</strong><small>reused / created</small></div>
                  <div className="workspace-metric"><span>Retries</span><strong>{recordedRetries}</strong><small>recorded task retries</small></div>
                  <div className="workspace-metric"><span>Elapsed</span><strong>{elapsedSeconds === null ? '—' : `${elapsedSeconds}s`}</strong><small>run duration</small></div>
                  <div className="workspace-metric"><span>Average task</span><strong>{averageTaskSeconds === null ? '—' : `${averageTaskSeconds}s`}</strong><small>completed task duration</small></div>
                </div>
                {decision.conditions?.length > 0 && <section className="results-list-card"><h3>Conditions and next steps</h3><ul>{decision.conditions.map((item, index) => <li key={`${index}-${item}`}>{item}</li>)}</ul></section>}
                {decision.critical_risks?.length > 0 && <section className="results-list-card risks"><h3><AlertTriangle size={15} /> Critical risks</h3><ul>{decision.critical_risks.map((item, index) => <li key={`${index}-${item}`}>{item}</li>)}</ul></section>}
                <section className="results-task-list"><h3>Agent task outputs</h3>
                  {tasks.map((task) => {
                    const result = taskResults.find((item) => item.task_id === task.task_id);
                    const agent = agents.find((item) => item.agent_id === task.agent_id);
                    return <article key={task.task_id}><div className="inspector-title-row"><strong>{task.title}</strong><span className={`step-status-chip ${taskStatus(task)}`}>{taskStatus(task)}</span></div><small>{agent?.role.replaceAll('_', ' ') || task.agent_id}</small><p>{result?.summary || 'No result recorded for this task.'}</p>{result?.findings?.length > 0 && <ul>{result.findings.map((finding, index) => <li key={`${index}-${finding}`}>{finding}</li>)}</ul>}{result?.evidence_refs?.length > 0 && <div className="evidence-ref-list">Evidence: {result.evidence_refs.join(', ')}</div>}</article>;
                  })}
                </section>
                {verification && <section className="results-list-card"><h3><ShieldCheck size={15} /> Verification</h3><p>{verification.passed ? 'Verification gates passed.' : 'Verification identified gaps that need review.'} Evidence score: {Math.round(verification.score * 100)}%.</p>{verification.missing_evidence?.length > 0 && <ul>{verification.missing_evidence.map((item, index) => <li key={`${index}-${item}`}>{item}</li>)}</ul>}</section>}
                <p className="unavailable-metrics-note">Provider-reported cost is shown separately from an estimate. Estimates use the optional per-million-token rates configured in .env and provider-reported prompt and completion tokens; verify rates for the selected model. Registry duration measures matching, optional semantic reranking, and team selection together.</p>
              </>
            ) : <div className="workspace-empty-state"><div><FileCheck size={22} /></div><h3>Results appear after a run finishes</h3><p>Task findings, decision, evidence references, verification, and recorded run metrics will be shown here.</p></div>}
          </div>
        )}

        {/* TAB 6: CROSS-EVALUATION ("How it evaluates output one with other") */}
        {activeTab === 'evaluation' && (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
            <div style={{ fontSize: 12, fontWeight: 700, color: 'var(--text-muted)', textTransform: 'uppercase' }}>
              Contradiction & Conflict Resolution Matrix
            </div>

            {decision?.critical_risks?.length > 0 ? (
              <div className="contradiction-matrix-card">
                <div className="contradiction-header">
                  <AlertTriangle size={16} />
                  <span>Surfaced Cross-Agent Claim Conflicts</span>
                </div>
                <div style={{ display: 'flex', flexDirection: 'column', gap: 8, marginTop: 4 }}>
                  {decision.critical_risks.map((risk, i) => (
                    <div
                      key={i}
                      style={{
                        padding: '8px 12px',
                        background: 'rgba(190, 18, 60, 0.06)',
                        borderRadius: 8,
                        fontSize: 12,
                        color: '#9f1239',
                        lineHeight: 1.4,
                      }}
                    >
                      {risk}
                    </div>
                  ))}
                </div>
              </div>
            ) : (
              <div style={{ textAlign: 'center', padding: '32px', color: 'var(--text-muted)', fontSize: 12 }}>
                No active contradiction data yet. Run a case to compare specialist findings!
              </div>
            )}

            {/* Gates */}
            {verification?.required_gates && (
              <div style={{ background: 'rgba(15,23,42,0.03)', border: '1px solid var(--border-subtle)', borderRadius: 12, padding: 14 }}>
                <div style={{ fontWeight: 600, color: 'var(--text-primary)', fontSize: 12, marginBottom: 8, display: 'flex', alignItems: 'center', gap: 6 }}>
                  <ShieldCheck size={14} color="var(--accent-emerald)" />
                  <span>Mandatory Sign-off Gates</span>
                </div>
                <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
                  {verification.required_gates.map((gate, i) => (
                    <div key={i} style={{ display: 'flex', alignItems: 'center', gap: 8, fontSize: 12, color: 'var(--text-secondary)' }}>
                      <CheckCircle2 size={12} color="var(--accent-emerald)" />
                      <span>{gate}</span>
                    </div>
                  ))}
                </div>
              </div>
            )}
          </div>
        )}
      </div>
    </aside>
  );
}
