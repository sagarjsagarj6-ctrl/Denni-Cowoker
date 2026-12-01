import React, { useState, useEffect } from 'react';
import { 
  Search, 
  ShieldCheck, 
  Cpu, 
  Wrench, 
  Sparkles, 
  BookOpen,
  Activity,
  ChevronDown,
  ChevronUp,
  Clock3,
  Trash2,
} from 'lucide-react';
import { api } from '../api/client';

export default function AgentsRegisterPanel() {
  const [agents, setAgents] = useState([]);
  const [filterType, setFilterType] = useState('all');
  const [searchQuery, setSearchQuery] = useState('');
  const [loading, setLoading] = useState(true);
  const [expandedAgentId, setExpandedAgentId] = useState(null);
  const [historyByAgent, setHistoryByAgent] = useState({});
  const [historyLoadingId, setHistoryLoadingId] = useState(null);
  const [isClearing, setIsClearing] = useState(false);
  const [registryError, setRegistryError] = useState('');
  const [registryNotice, setRegistryNotice] = useState('');

  useEffect(() => {
    async function loadAgents() {
      try {
        const res = await api.getAgentsRegistry();
        setAgents(res.agents || []);
      } catch (err) {
        console.error('Failed to load agents:', err);
      } finally {
        setLoading(false);
      }
    }
    loadAgents();
  }, []);

  async function toggleHistory(agentId) {
    if (expandedAgentId === agentId) {
      setExpandedAgentId(null);
      return;
    }
    setExpandedAgentId(agentId);
    if (historyByAgent[agentId]) return;
    setHistoryLoadingId(agentId);
    try {
      const response = await api.getAgentHistory(agentId);
      setHistoryByAgent((current) => ({ ...current, [agentId]: response.executions || [] }));
    } catch (err) {
      console.error('Failed to load agent execution history:', err);
      setHistoryByAgent((current) => ({ ...current, [agentId]: [] }));
    } finally {
      setHistoryLoadingId(null);
    }
  }

  async function clearRegistry() {
    const confirmed = window.confirm(
      'Clear all registered agent definitions and their execution/performance history? This will not delete runs, documents, or settings.',
    );
    if (!confirmed) return;

    setIsClearing(true);
    setRegistryError('');
    setRegistryNotice('');
    try {
      await api.clearAgentsRegistry();
      setAgents([]);
      setHistoryByAgent({});
      setExpandedAgentId(null);
      setFilterType('all');
      setSearchQuery('');
      setRegistryNotice('Agent registry cleared. Run a task to create fresh agents.');
    } catch (err) {
      console.error('Failed to clear agents registry:', err);
      setRegistryError(err.message || 'Failed to clear the agent registry.');
    } finally {
      setIsClearing(false);
    }
  }

  const filteredAgents = agents.filter((agent) => {
    const matchesFilter = filterType === 'all' || agent.type === filterType;
    const matchesSearch = 
      agent.name.toLowerCase().includes(searchQuery.toLowerCase()) ||
      agent.description.toLowerCase().includes(searchQuery.toLowerCase()) ||
      agent.role.toLowerCase().includes(searchQuery.toLowerCase());
    return matchesFilter && matchesSearch;
  });

  return (
    <div style={{ flex: 1, overflowY: 'auto', padding: '24px' }}>
      <div style={{ maxWidth: '1100px', margin: '0 auto', display: 'flex', flexDirection: 'column', gap: '20px' }}>
        {/* Header and Controls */}
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: '16px' }}>
          <div>
            <h2 style={{ fontFamily: 'var(--font-heading)', fontSize: '20px', fontWeight: 700, color: 'var(--text-primary)' }}>
              Agents Register & Capability Catalog
            </h2>
            <p style={{ fontSize: '13px', color: 'var(--text-secondary)' }}>
              Persistent specialist definitions available for exact capability reuse.
            </p>
          </div>

          <div style={{ display: 'flex', alignItems: 'center', gap: '10px' }}>
            <button
              type="button"
              onClick={clearRegistry}
              disabled={loading || isClearing}
              title="Clear registered agents and their execution history"
              style={{
                display: 'inline-flex',
                alignItems: 'center',
                gap: 6,
                height: 34,
                padding: '0 10px',
                border: '1px solid rgba(220,38,38,0.25)',
                borderRadius: 7,
                background: 'rgba(220,38,38,0.06)',
                color: 'var(--accent-rose)',
                fontSize: 12,
                fontWeight: 600,
                cursor: loading || isClearing ? 'not-allowed' : 'pointer',
                opacity: loading || isClearing ? 0.6 : 1,
              }}
            >
              <Trash2 size={14} />
              {isClearing ? 'Clearing…' : 'Clear registry'}
            </button>

            {/* Search */}
            <div style={{ position: 'relative', width: '220px' }}>
              <Search size={14} style={{ position: 'absolute', left: 10, top: 11, color: 'var(--text-muted)' }} />
              <input
                type="text"
                placeholder="Search agents..."
                value={searchQuery}
                onChange={(e) => setSearchQuery(e.target.value)}
                className="form-input"
                style={{ paddingLeft: '30px', fontSize: '12px', height: '34px' }}
              />
            </div>

            {/* Filter Tabs */}
            <div style={{ display: 'flex', background: 'rgba(15,23,42,0.04)', padding: 3, borderRadius: 8, border: '1px solid var(--border-subtle)' }}>
              {['all', 'coordinator', 'retriever', 'specialist', 'evaluator'].map((tab) => (
                <button
                  key={tab}
                  onClick={() => setFilterType(tab)}
                  style={{
                    background: filterType === tab ? 'var(--accent-primary)' : 'transparent',
                    color: filterType === tab ? '#fff' : 'var(--text-secondary)',
                    border: 'none',
                    padding: '4px 10px',
                    borderRadius: 6,
                    fontSize: '11px',
                    fontWeight: 600,
                    textTransform: 'capitalize',
                    cursor: 'pointer',
                    transition: 'all 0.2s',
                  }}
                >
                  {tab}
                </button>
              ))}
            </div>
          </div>
        </div>

        {(registryError || registryNotice) && (
          <div
            role={registryError ? 'alert' : 'status'}
            style={{
              padding: '9px 12px',
              borderRadius: 8,
              border: `1px solid ${registryError ? 'rgba(220,38,38,0.25)' : 'rgba(16,185,129,0.25)'}`,
              background: registryError ? 'rgba(220,38,38,0.06)' : 'rgba(16,185,129,0.06)',
              color: registryError ? 'var(--accent-rose)' : 'var(--accent-emerald)',
              fontSize: 12,
            }}
          >
            {registryError || registryNotice}
          </div>
        )}

        {/* Agents Grid */}
        {loading ? (
          <div style={{ textAlign: 'center', padding: '60px', color: 'var(--text-muted)' }}>
            Loading agents registry...
          </div>
        ) : filteredAgents.length === 0 ? (
          <div style={{ textAlign: 'center', padding: '56px 24px', color: 'var(--text-muted)' }}>
            {agents.length === 0
              ? 'No reusable agents are registered yet. Run a task to create the first capability-based agent.'
              : 'No registered agent matches this search or filter.'}
          </div>
        ) : (
          <div className="agents-grid" style={{ padding: 0 }}>
            {filteredAgents.map((agent) => (
              <div key={agent.agent_id} className="agent-register-card">
                <div className="agent-card-top">
                  <div className="agent-card-info">
                    <div className={`agent-card-avatar ${agent.type}`}>
                      {agent.type === 'coordinator' && <Sparkles size={22} />}
                      {agent.type === 'retriever' && <BookOpen size={22} />}
                      {agent.type === 'specialist' && <Cpu size={22} />}
                      {agent.type === 'evaluator' && <ShieldCheck size={22} />}
                    </div>
                    <div>
                      <div className="agent-card-name">{agent.name}</div>
                      <div style={{ display: 'flex', gap: 6, marginTop: 4 }}>
                        <span className="agent-card-role-badge">{agent.type}</span>
                        <span className="agent-card-role-badge" style={{ color: 'var(--accent-cyan)' }}>
                          {agent.role}
                        </span>
                      </div>
                    </div>
                  </div>
                </div>

                <div className="agent-card-desc">{agent.description}</div>

                <div
                  style={{
                    display: 'grid',
                    gridTemplateColumns: 'repeat(2, minmax(0, 1fr))',
                    gap: 8,
                    padding: '10px 12px',
                    border: '1px solid var(--border-subtle)',
                    borderRadius: 9,
                    background: 'var(--bg-secondary)',
                  }}
                >
                  <div>
                    <div style={{ fontSize: 10, color: 'var(--text-muted)' }}>Attempts</div>
                    <strong style={{ fontSize: 13, color: 'var(--text-primary)' }}>
                      {agent.performance?.attempted_count ?? 0}
                    </strong>
                  </div>
                  <div>
                    <div style={{ fontSize: 10, color: 'var(--text-muted)' }}>Succeeded</div>
                    <strong style={{ fontSize: 13, color: 'var(--text-primary)' }}>
                      {agent.performance?.succeeded_count ?? 0}
                    </strong>
                  </div>
                  <div>
                    <div style={{ fontSize: 10, color: 'var(--text-muted)' }}>Failed</div>
                    <strong style={{ fontSize: 13, color: 'var(--text-primary)' }}>
                      {agent.performance?.failed_count ?? 0}
                    </strong>
                  </div>
                  <div>
                    <div style={{ fontSize: 10, color: 'var(--text-muted)' }}>Selection score</div>
                    <strong style={{ fontSize: 13, color: 'var(--text-primary)' }}>
                      {!agent.performance?.attempted_count
                        ? '—'
                        : `${Math.round(agent.performance.reliability_score * 100)}%`}
                    </strong>
                  </div>
                  <div style={{ gridColumn: '1 / -1', fontSize: 10, color: 'var(--text-muted)' }}>
                    Historical cost estimate per task:{' '}
                    {agent.performance?.estimated_cost_per_attempt_usd == null
                      ? 'unavailable until provider token usage and both operator rates are recorded'
                      : `$${agent.performance.estimated_cost_per_attempt_usd.toFixed(6)} from ${agent.performance.token_usage_attempt_count} measured attempt(s)`}
                  </div>
                  <div style={{ gridColumn: '1 / -1', fontSize: 10, color: 'var(--text-muted)' }}>
                    Observed success rate:{' '}
                    {agent.performance?.success_rate == null
                      ? 'no completed attempts'
                      : `${Math.round(agent.performance.success_rate * 100)}%`}
                  </div>
                </div>

                {agent.performance?.capability_success_rates?.length > 0 && (
                  <div style={{ padding: '8px 10px', border: '1px solid var(--border-subtle)', borderRadius: 8 }}>
                    <div style={{ fontSize: 10, color: 'var(--text-muted)', marginBottom: 6 }}>
                      Observed task success by capability
                    </div>
                    <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6 }}>
                      {agent.performance.capability_success_rates.map((metric) => (
                        <span key={metric.capability_key} className="tool-chip">
                          {metric.capability_key.replaceAll('_', ' ')} ·{' '}
                          {Math.round(metric.success_rate * 100)}% ({metric.succeeded_count}/{metric.attempted_count})
                        </span>
                      ))}
                    </div>
                  </div>
                )}

                {/* Capabilities */}
                <div>
                  <div style={{ fontSize: '11px', fontWeight: 600, color: 'var(--text-muted)', marginBottom: 6 }}>
                    Capabilities & Signals
                  </div>
                  <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6 }}>
                    {agent.capabilities?.map((cap, i) => (
                      <span
                        key={i}
                        style={{
                          fontSize: '11px',
                          padding: '2px 8px',
                          borderRadius: 6,
                          background: 'rgba(99,102,241,0.08)',
                          border: '1px solid rgba(99,102,241,0.2)',
                          color: '#3730a3',
                        }}
                      >
                        {cap}
                      </span>
                    ))}
                  </div>
                </div>

                {/* Assigned Tools */}
                <div>
                  <div style={{ fontSize: '11px', fontWeight: 600, color: 'var(--text-muted)', marginBottom: 6 }}>
                    Scoped Tools
                  </div>
                  <div className="agent-card-tools">
                    {agent.tools?.map((tool, i) => (
                      <span key={i} className="tool-chip">
                        <Wrench size={10} /> {tool}
                      </span>
                    ))}
                  </div>
                </div>

                {/* Model Route */}
                <div
                  style={{
                    background: 'var(--bg-secondary)',
                    padding: '8px 10px',
                    borderRadius: 8,
                    border: '1px solid rgba(15,23,42,0.04)',
                    fontSize: '11px',
                    color: 'var(--text-muted)',
                  }}
                >
                  <div style={{ display: 'flex', justifyContent: 'space-between', marginBottom: 4 }}>
                    <span>Model route: <strong style={{ color: 'var(--text-secondary)' }}>{agent.model}</strong></span>
                    <span
                      style={{ color: 'var(--text-muted)' }}
                      title={agent.capability_fingerprint}
                    >
                      {agent.lifecycle_state} · v{agent.version} · {agent.capability_fingerprint?.slice(0, 12)}
                    </span>
                  </div>
                </div>

                <div>
                  <button
                    type="button"
                    onClick={() => toggleHistory(agent.agent_id)}
                    aria-expanded={expandedAgentId === agent.agent_id}
                    style={{
                      display: 'flex',
                      alignItems: 'center',
                      gap: 7,
                      padding: '4px 0',
                      border: 0,
                      background: 'transparent',
                      color: 'var(--accent-primary)',
                      fontSize: 12,
                      fontWeight: 600,
                      cursor: 'pointer',
                    }}
                  >
                    <Activity size={14} />
                    Recent executions
                    {expandedAgentId === agent.agent_id ? <ChevronUp size={14} /> : <ChevronDown size={14} />}
                  </button>
                  {expandedAgentId === agent.agent_id && (
                    <div style={{ display: 'grid', gap: 7, marginTop: 5 }}>
                      {historyLoadingId === agent.agent_id ? (
                        <span style={{ fontSize: 11, color: 'var(--text-muted)' }}>Loading execution history…</span>
                      ) : (historyByAgent[agent.agent_id] || []).length === 0 ? (
                        <span style={{ fontSize: 11, color: 'var(--text-muted)' }}>No recorded executions yet.</span>
                      ) : historyByAgent[agent.agent_id].map((execution) => (
                        <div
                          key={execution.execution_id}
                          style={{
                            display: 'flex',
                            justifyContent: 'space-between',
                            alignItems: 'center',
                            gap: 10,
                            padding: '7px 9px',
                            borderRadius: 7,
                            background: 'var(--bg-secondary)',
                            fontSize: 11,
                          }}
                        >
                          <span style={{ color: execution.status === 'succeeded' ? 'var(--accent-emerald)' : 'var(--accent-rose)' }}>
                            {execution.status} · {execution.task_id}
                          </span>
                          <span style={{ display: 'inline-flex', alignItems: 'center', gap: 4, color: 'var(--text-muted)', whiteSpace: 'nowrap' }}>
                            <Clock3 size={11} /> {execution.duration_ms} ms · {execution.model_calls} model calls
                          </span>
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}
