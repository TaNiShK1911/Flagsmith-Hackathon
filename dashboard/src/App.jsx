import React, { useState, useEffect, useCallback, useRef } from 'react'

const API_BASE = ''  // Same origin via proxy

function formatUSD(val) {
  if (val >= 1000) return `$${(val / 1000).toFixed(1)}k`
  if (val >= 1) return `$${val.toFixed(2)}`
  return `$${val.toFixed(4)}`
}

export default function App() {
  const [spend, setSpend] = useState(null)
  const [proposal, setProposal] = useState(null)
  const [pricesMeta, setPricesMeta] = useState(null)
  const [toast, setToast] = useState(null)
  const [actionErrors, setActionErrors] = useState([])
  const [simulating, setSimulating] = useState(false)
  const [simCount, setSimCount] = useState(50)
  const [auditLog, setAuditLog] = useState([])
  const [spendHistory, setSpendHistory] = useState([])
  const intervalRef = useRef(null)

  // Poll spend, proposals, audit log, and prices metadata
  const fetchData = useCallback(async () => {
    try {
      const [spendRes, proposalRes, auditRes, pricesRes] = await Promise.all([
        fetch(`${API_BASE}/api/spend`),
        fetch(`${API_BASE}/api/proposal/latest`),
        fetch(`${API_BASE}/api/audit`),
        fetch(`${API_BASE}/api/prices`),
      ])
      const spendData = await spendRes.json()
      const proposalData = await proposalRes.json()
      const auditData = await auditRes.json()
      const pricesData = await pricesRes.json()
      setSpend(spendData)
      setProposal(proposalData?.status !== 'none' ? proposalData : null)
      setPricesMeta(pricesData?._meta || null)
      if (Array.isArray(auditData?.entries)) {
        setAuditLog(auditData.entries.map(e => ({
          ts: e.ts,
          action: e.action,
          detail: e.proposal_id || e.flag || JSON.stringify(e),
        })))
      }

      // Track history for the spend curve
      setSpendHistory(prev => {
        const next = [...prev, { t: Date.now(), v: spendData.cost_per_hr_usd }]
        return next.slice(-60) // Keep last 60 data points
      })
    } catch (err) {
      console.error('fetch error:', err)
    }
  }, [])

  useEffect(() => {
    fetchData()
    intervalRef.current = setInterval(fetchData, 2000)
    return () => clearInterval(intervalRef.current)
  }, [fetchData])

  // Simulate spike
  const handleSimulate = async () => {
    setSimulating(true)
    setToast({ text: `Sending ${simCount} simulated requests...`, type: 'info' })
    try {
      const res = await fetch(`${API_BASE}/simulate`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          requests_count: simCount,
          identity: 'runaway-bot-99',
          plan: 'free',
          delay_ms: 50,
        }),
      })
      const data = await res.json()
      setToast({
        text: `✅ Simulated ${data.simulated_requests} requests · Total: ${formatUSD(data.total_cost_usd)}`,
        type: 'success',
      })
      setTimeout(fetchData, 500)
    } catch (err) {
      setToast({ text: `❌ Simulation failed: ${err.message}`, type: 'error' })
    } finally {
      setSimulating(false)
      setTimeout(() => setToast(null), 5000)
    }
  }

  // Approve a tier
  const handleApprove = async (proposalId, tierName) => {
    let confirmEnv = ''
    if (proposal?.env === 'production') {
      const typed = window.prompt("Production change! Type 'production' to confirm:")
      if (typed !== 'production') {
        setToast({ text: '🚫 Production confirmation cancelled', type: 'info' })
        setTimeout(() => setToast(null), 3000)
        return
      }
      confirmEnv = typed
    }
    setToast({ text: `Applying ${tierName}...`, type: 'info' })
    setActionErrors([])
    try {
      const qs = confirmEnv ? `?confirm_env=${encodeURIComponent(confirmEnv)}` : ''
      const res = await fetch(`${API_BASE}/api/approve/${proposalId}/${tierName}${qs}`, {
        method: 'POST',
      })
      const data = await res.json()
      const results = Array.isArray(data.results) ? data.results : []
      const allOk = res.ok && results.length > 0 && results.every(r => r.success)
      if (!allOk) {
        setActionErrors(results.filter(r => !r.success))
        throw new Error(data.detail || 'One or more flag updates failed')
      }
      setToast({
        text: `✅ ${tierName} approved and all flags updated!`,
        type: 'success',
      })
      fetchData()
    } catch (err) {
      setToast({ text: `❌ Approval failed: ${err.message}`, type: 'error' })
      fetchData()
    }
    setTimeout(() => setToast(null), 6000)
  }

  // Reject
  const handleReject = async (proposalId) => {
    try {
      await fetch(`${API_BASE}/api/reject/${proposalId}`, { method: 'POST' })
      setToast({ text: '🚫 Proposal rejected', type: 'info' })
      setAuditLog(prev => [{
        ts: new Date().toISOString(),
        action: 'reject',
        detail: proposalId,
      }, ...prev])
      fetchData()
    } catch (err) {
      setToast({ text: `❌ ${err.message}`, type: 'error' })
    }
    setTimeout(() => setToast(null), 5000)
  }

  // Rollback
  const handleRollback = async (proposalId) => {
    setToast({ text: 'Rolling back...', type: 'info' })
    setActionErrors([])
    try {
      const res = await fetch(`${API_BASE}/api/rollback/${proposalId}`, { method: 'POST' })
      const data = await res.json()
      const results = Array.isArray(data.results) ? data.results : []
      const allOk = res.ok && results.length > 0 && results.every(r => r.success)
      if (!allOk) {
        setActionErrors(results.filter(r => !r.success))
        throw new Error(data.detail || 'One or more rollback commands failed')
      }
      setToast({ text: '↩️ Rollback complete', type: 'success' })
      fetchData()
    } catch (err) {
      setToast({ text: `❌ Rollback failed: ${err.message}`, type: 'error' })
      fetchData()
    }
    setTimeout(() => setToast(null), 6000)
  }

  // Trigger agent manually
  const handleTriggerAgent = async () => {
    setToast({ text: '🔍 Running agent analysis...', type: 'info' })
    try {
      const res = await fetch(`${API_BASE}/api/agent/trigger`, { method: 'POST' })
      const data = await res.json()
      if (data.error) {
        setToast({ text: `❌ Agent error: ${data.error}`, type: 'error' })
      } else if (data.id) {
        setToast({ text: `✅ Agent created proposal: ${data.id}`, type: 'success' })
      } else {
        setToast({ text: 'ℹ️ No action needed (below threshold or proposal exists)', type: 'info' })
      }
      fetchData()
    } catch (err) {
      setToast({ text: `❌ Agent error: ${err.message}`, type: 'error' })
    }
    setTimeout(() => setToast(null), 5000)
  }

  // Reset
  const handleReset = async () => {
    await fetch(`${API_BASE}/api/clear-telemetry`, { method: 'POST' })
    setSpendHistory([])
    setProposal(null)
    setAuditLog([])
    setToast({ text: '🗑️ Telemetry cleared', type: 'info' })
    setTimeout(() => setToast(null), 3000)
    fetchData()
  }

  const gaugeColor = !spend ? 'ok'
    : spend.cost_per_hr_usd > (spend.threshold_usd_hr || 50) ? 'danger'
    : spend.cost_per_hr_usd > (spend.threshold_usd_hr || 50) * 0.5 ? 'warning'
    : 'ok'

  const gaugePercent = spend
    ? Math.min(100, (spend.cost_per_hr_usd / (spend.threshold_usd_hr || 50)) * 100)
    : 0

  return (
    <div className="app">
      {/* Header */}
      <header>
        <h1>
          <span className="logo">⚡</span>
          TokenThrottle
          <span style={{ fontSize: '0.7rem', color: 'var(--text-dim)', fontWeight: 400 }}>
            AI FinOps Circuit Breaker
          </span>
        </h1>
        <div style={{ display: 'flex', gap: '8px', alignItems: 'center' }}>
          <span className={`status-badge ${spend?.is_spike ? 'spike' : 'ok'}`}>
            {spend?.is_spike ? '🔥 SPIKE DETECTED' : '✅ Normal'}
          </span>
          <button className="btn btn-outline" onClick={handleReset} style={{ fontSize: '0.75rem' }}>
            Reset
          </button>
        </div>
      </header>

      {/* Top row: Gauge + Segments */}
      <div className="grid">
        <div className="card">
          <h2>🔥 Burn Rate</h2>
          <div className="gauge-container">
            <div className={`gauge-value ${gaugeColor}`}>
              {spend ? `$${spend.cost_per_hr_usd.toFixed(2)}` : '$0.00'}
            </div>
            <div className="gauge-label">
              per hour (threshold: ${spend?.threshold_usd_hr || 50}/hr)
            </div>
            <div className="gauge-bar">
              <div
                className="gauge-fill"
                style={{
                  width: `${gaugePercent}%`,
                  background: gaugeColor === 'danger' ? 'var(--red)'
                    : gaugeColor === 'warning' ? 'var(--yellow)'
                    : 'var(--green)',
                }}
              />
            </div>
          </div>
          <div className="counts" style={{ marginTop: '12px' }}>
            <div className="count-item">
              <div className="count-dot simulated" />
              Simulated: {spend?.simulated_count || 0}
            </div>
            <div className="count-item">
              <div className="count-dot real" />
              Real: {spend?.real_count || 0}
            </div>
            <div className="count-item" style={{ color: 'var(--text-dim)' }}>
              Events: {spend?.total_events || 0}
            </div>
          </div>

          {spendHistory.length > 1 && (() => {
            const maxVal = Math.max(spend?.threshold_usd_hr || 50, ...spendHistory.map(p => p.v), 1)
            const w = 320
            const h = 56
            const pts = spendHistory.map((p, idx) => {
              const x = (idx / Math.max(spendHistory.length - 1, 1)) * w
              const y = h - (p.v / maxVal) * (h - 6) - 3
              return `${x.toFixed(1)},${y.toFixed(1)}`
            }).join(' ')
            const threshY = h - ((spend?.threshold_usd_hr || 50) / maxVal) * (h - 6) - 3
            return (
              <div style={{ marginTop: '12px' }}>
                <div style={{ fontSize: '0.7rem', color: 'var(--text-dim)', marginBottom: '4px' }}>
                  Measured Spend Curve ($/hr)
                </div>
                <svg viewBox={`0 0 ${w} ${h}`} style={{ width: '100%', height: '56px', background: 'rgba(255,255,255,0.02)', borderRadius: '6px' }}>
                  <line x1="0" y1={threshY} x2={w} y2={threshY} stroke="rgba(239,68,68,0.4)" strokeDasharray="4 4" strokeWidth="1" />
                  <polyline fill="none" stroke="var(--blue)" strokeWidth="2" points={pts} />
                </svg>
              </div>
            )
          })()}
        </div>

        <div className="card">
          <h2>📊 Spend by Segment</h2>
          {spend?.by_segment && Object.keys(spend.by_segment).length > 0 ? (
            <ul className="segment-list">
              {Object.entries(spend.by_segment)
                .sort(([, a], [, b]) => b - a)
                .map(([seg, cost]) => {
                  const pct = spend.total_cost_usd > 0
                    ? (cost / spend.total_cost_usd * 100)
                    : 0
                  const isCulprit = pct >= 50
                  return (
                    <li key={seg} className="segment-item">
                      <span style={{ minWidth: '80px' }}>
                        {isCulprit ? '🎯 ' : ''}{seg}
                      </span>
                      <div className="segment-bar-container">
                        <div className="segment-bar">
                          <div
                            className={`segment-bar-fill ${isCulprit ? 'culprit' : ''}`}
                            style={{ width: `${pct}%` }}
                          />
                        </div>
                      </div>
                      <span style={{ minWidth: '70px', textAlign: 'right', fontVariantNumeric: 'tabular-nums' }}>
                        {formatUSD(cost)} ({pct.toFixed(0)}%)
                      </span>
                    </li>
                  )
                })}
            </ul>
          ) : (
            <p style={{ color: 'var(--text-dim)', fontStyle: 'italic' }}>No events yet</p>
          )}

          {/* Top identities */}
          {spend?.by_identity && Object.keys(spend.by_identity).length > 0 && (
            <div style={{ marginTop: '12px' }}>
              <h2 style={{ fontSize: '0.75rem' }}>Top Identities</h2>
              {Object.entries(spend.by_identity)
                .sort(([, a], [, b]) => b - a)
                .slice(0, 3)
                .map(([id, cost]) => (
                  <div key={id} style={{ fontSize: '0.8rem', color: 'var(--text-dim)', padding: '2px 0' }}>
                    <code>{id}</code>: {formatUSD(cost)}
                  </div>
                ))}
            </div>
          )}
        </div>
      </div>

      {/* Simulator */}
      <div className="card grid-full" style={{ marginBottom: '16px' }}>
        <h2>🧪 Spike Simulator</h2>
        <div className="simulator">
          <label style={{ fontSize: '0.85rem', color: 'var(--text-dim)' }}>Requests:</label>
          <input
            type="number"
            value={simCount}
            onChange={e => setSimCount(Math.max(1, parseInt(e.target.value) || 1))}
            min="1"
            max="500"
          />
          <button
            className="btn btn-red"
            onClick={handleSimulate}
            disabled={simulating}
          >
            {simulating ? (
              <><span className="spinner" /> Simulating...</>
            ) : (
              '⚡ Simulate Runaway Loop'
            )}
          </button>
          <button className="btn btn-blue" onClick={handleTriggerAgent}>
            🔍 Run Agent Now
          </button>
          <span style={{ fontSize: '0.75rem', color: 'var(--text-dim)' }}>
            Sends {simCount} requests as <code>runaway-bot-99</code> (free_tier) at frontier prices
          </span>
        </div>
      </div>

      {/* Proposal */}
      {(proposal && (proposal.status === 'pending' || proposal.status === 'failed')) && (
        <div className="card proposal grid-full" style={{ marginBottom: '16px' }}>
          <div className="proposal-header">
            <h2>
              🛡️ Agent Proposal
              {pricesMeta && pricesMeta.verified === false && (
                <span style={{
                  marginLeft: '10px',
                  fontSize: '0.7rem',
                  padding: '2px 8px',
                  borderRadius: '10px',
                  background: 'rgba(234,179,8,0.15)',
                  color: 'var(--yellow)',
                  border: '1px solid rgba(234,179,8,0.35)',
                }}>
                  ⚠️ Prices unverified
                </span>
              )}
            </h2>
            <span style={{ fontSize: '0.75rem', color: 'var(--text-dim)' }}>
              ID: <code>{proposal.id}</code> · {proposal.target_segment} · env: <code>{proposal.env}</code>
              {proposal.read_source && <> · read: <code>{proposal.read_source}</code></>}
            </span>
          </div>

          {actionErrors.length > 0 && (
            <div style={{
              background: 'rgba(239, 68, 68, 0.12)',
              border: '1px solid var(--red)',
              borderRadius: '8px',
              padding: '10px 12px',
              marginBottom: '12px',
              fontSize: '0.8rem',
            }}>
              <strong>❌ CLI Execution Errors:</strong>
              {actionErrors.map((err, idx) => (
                <div key={idx} style={{ marginTop: '4px' }}>
                  <code>{err.flag || err.action || 'cli'}</code>: {err.error || 'Unknown error'}
                </div>
              ))}
            </div>
          )}

          {/* Culprit info */}
          {proposal.culprit && (
            <div style={{
              background: 'rgba(239, 68, 68, 0.08)',
              border: '1px solid rgba(239, 68, 68, 0.2)',
              borderRadius: '8px',
              padding: '12px',
              marginBottom: '16px',
              fontSize: '0.85rem',
            }}>
              <strong>🎯 Culprit:</strong> Segment <code>{proposal.culprit.segment}</code> —
              {' '}{(proposal.culprit.share_of_spend * 100).toFixed(0)}% of spend
              {proposal.culprit.top_identity && (
                <> · Top identity: <code>{proposal.culprit.top_identity}</code>
                {' '}({(proposal.culprit.top_identity_share * 100).toFixed(0)}%)</>
              )}
            </div>
          )}

          {/* Tiers */}
          {proposal.tiers?.map(tier => (
            <div key={tier.name} className="tier-card">
              <h3>
                {tier.name === 'tier1' ? '🟡' : '🟠'} {tier.name.toUpperCase()}
                <span style={{ fontSize: '0.75rem', color: 'var(--text-dim)', fontWeight: 400 }}>
                  — {tier.description}
                </span>
              </h3>
              {tier.changes?.map((change, i) => (
                <div key={i} className="change-row">
                  <code>{change.flag}</code>
                  <span className="change-old">{change.old}</span>
                  <span className="change-arrow">→</span>
                  <span className="change-new">{change.new}</span>
                </div>
              ))}
              <div className="savings">
                💰 Projected savings: ${tier.projected_savings_usd_per_hr?.toFixed(2)}/hr
              </div>
              <div className="btn-group">
                <button
                  className="btn btn-green"
                  onClick={() => handleApprove(proposal.id, tier.name)}
                >
                  ✅ Approve {tier.name.toUpperCase()}
                </button>
              </div>
            </div>
          ))}

          {/* Assumptions */}
          {proposal.assumptions && (
            <div style={{ marginTop: '12px' }}>
              <h2 style={{ fontSize: '0.75rem' }}>Assumptions</h2>
              <ul className="assumptions">
                {proposal.assumptions.map((a, i) => <li key={i}>{a}</li>)}
              </ul>
            </div>
          )}

          {/* Reject + hash */}
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginTop: '16px' }}>
            <button className="btn btn-outline" onClick={() => handleReject(proposal.id)}>
              🚫 Reject
            </button>
            <span style={{ fontSize: '0.65rem', color: 'var(--text-dim)', fontFamily: 'monospace' }}>
              Hash: {proposal.hash?.substring(0, 16)}...
            </span>
          </div>
        </div>
      )}

      {/* Approved or partially failed proposal — show measured vs projected + rollback */}
      {proposal && (proposal.status === 'approved' || proposal.status === 'failed') && (() => {
        const appliedTier = proposal.tiers?.find(t => t.name === proposal.approved_tier)
        const projectedSaving = appliedTier?.projected_savings_usd_per_hr ?? 0
        const beforeBurn = proposal.spend_snapshot?.cost_per_hr_usd ?? 0
        const measuredBurn = spend?.cost_per_hr_usd ?? 0
        const measuredSaving = Math.max(0, beforeBurn - measuredBurn)
        return (
          <div className="card grid-full" style={{
            marginBottom: '16px',
            borderColor: proposal.status === 'approved' ? 'var(--green)' : 'var(--red)',
          }}>
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: '16px', flexWrap: 'wrap' }}>
              <div>
                <h2>{proposal.status === 'approved' ? '✅ Active Override' : '⚠️ Partial Failure (Rollback Available)'}</h2>
                <p style={{ fontSize: '0.85rem' }}>
                  {proposal.approved_tier?.toUpperCase()} on <code>{proposal.target_segment}</code>
                  <span style={{ color: 'var(--text-dim)', marginLeft: '10px' }}>
                    Measured (60s): <strong>${measuredBurn.toFixed(2)}/hr</strong>
                    {' '}· Measured reduction: <strong>${measuredSaving.toFixed(2)}/hr</strong>
                    {' '}vs Projected saving: <strong>${projectedSaving.toFixed(2)}/hr</strong>
                  </span>
                </p>
              </div>
              <button className="btn btn-yellow" onClick={() => handleRollback(proposal.id)}>
                ↩️ Rollback
              </button>
            </div>
          </div>
        )
      })()}

      {/* Averages + Audit log */}
      <div className="grid">
        <div className="card">
          <h2>📈 Request Averages</h2>
          <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '8px', fontSize: '0.9rem' }}>
            <div>
              <div style={{ color: 'var(--text-dim)', fontSize: '0.75rem' }}>Avg Input Tokens</div>
              <div style={{ fontWeight: 600, fontVariantNumeric: 'tabular-nums' }}>
                {spend?.avg_in_tokens?.toLocaleString() || 0}
              </div>
            </div>
            <div>
              <div style={{ color: 'var(--text-dim)', fontSize: '0.75rem' }}>Avg Output Tokens</div>
              <div style={{ fontWeight: 600, fontVariantNumeric: 'tabular-nums' }}>
                {spend?.avg_out_tokens?.toLocaleString() || 0}
              </div>
            </div>
            <div>
              <div style={{ color: 'var(--text-dim)', fontSize: '0.75rem' }}>Avg Steps</div>
              <div style={{ fontWeight: 600 }}>{spend?.avg_steps || 0}</div>
            </div>
            <div>
              <div style={{ color: 'var(--text-dim)', fontSize: '0.75rem' }}>Avg Chunks</div>
              <div style={{ fontWeight: 600 }}>{spend?.avg_chunks || 0}</div>
            </div>
          </div>
        </div>

        <div className="card">
          <h2>📋 Audit Log</h2>
          <div className="audit-log">
            {auditLog.length === 0 ? (
              <p style={{ color: 'var(--text-dim)', fontStyle: 'italic', fontSize: '0.8rem' }}>
                No actions yet
              </p>
            ) : (
              auditLog.map((entry, i) => (
                <div key={i} className="audit-entry">
                  <span style={{ color: 'var(--text-dim)' }}>
                    {new Date(entry.ts).toLocaleTimeString()}
                  </span>
                  {' '}
                  <span className="action">{entry.action}</span>
                  {' '}
                  {entry.detail}
                </div>
              ))
            )}
          </div>
        </div>
      </div>

      {/* Toast */}
      {toast && (
        <div className="toast" style={{
          borderColor: toast.type === 'error' ? 'var(--red)' :
            toast.type === 'success' ? 'var(--green)' : 'var(--blue)',
        }}>
          {toast.text}
        </div>
      )}
    </div>
  )
}
