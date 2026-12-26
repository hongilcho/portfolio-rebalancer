import React from 'react';
import { sortInvestmentAssets } from '../../utils/assetClasses';
import { formatKRW } from '../../utils/formatters';
import { classifyDriftAction } from '../../utils/calmMetrics';

const percent = value => value != null && Number.isFinite(Number(value)) ? `${Number(value).toFixed(1)}%` : '—';

export default function WeightDriftOverview({
  items = [],
  scaleMax,
  preserveOrder = false,
  calmMode = false,
  totalBaseKrw = 0,
}) {
  const rows = preserveOrder ? items : sortInvestmentAssets(items);
  const scale = Math.max(1, Number(scaleMax) || 0,
    ...rows.map(item => Math.abs(Number(item.drift_pct)) || 0));

  if (!calmMode) {
    return (
      <section className="section-card weight-drift-overview" aria-label="목표 대비 비중 차이">
        <div className="weight-drift-heading">
          <h3>목표 대비 비중 차이</h3>
          <span className="weight-drift-unit">%p</span>
        </div>
        <div className="weight-drift-legend" aria-hidden="true">
          <span>← 목표 미달</span><span>목표 초과 →</span>
        </div>
        {rows.length === 0 ? <p className="weight-drift-empty">비중 비교 대상 종목이 없습니다.</p> : (
          <ul className="weight-drift-list">
            {rows.map(item => {
              const drift = Number(item.drift_pct);
              const known = item.drift_pct != null && Number.isFinite(drift);
              const rounded = known ? Number(drift.toFixed(1)) : 0;
              const direction = !known ? 'unknown' : rounded > 0 ? 'over' : rounded < 0 ? 'under' : 'balanced';
              const difference = !known ? '비중 확인 필요' : rounded > 0 ? `초과 +${rounded.toFixed(1)}%p` : rounded < 0 ? `미달 −${Math.abs(rounded).toFixed(1)}%p` : '차이 0.0%p';
              return <li key={item.asset_id || item.group_id} className={`weight-drift-row is-${direction}`}>
                <div className="weight-drift-row-heading">
                  <span className="weight-drift-name">{item.name}</span>
                  <strong className="weight-drift-difference">{difference}</strong>
                </div>
                <div className="weight-drift-row-chart">
                  <span className="weight-drift-weights">현재 <b>{percent(item.weight_pct)}</b> · 목표 {percent(item.target_weight_pct)}</span>
                  <div className="weight-drift-track" aria-hidden="true">
                    <span className="weight-drift-center" />
                    {known && rounded !== 0 && <span className="weight-drift-fill" style={{
                      width: `${Math.min(50, Math.abs(drift) / scale * 50)}%`,
                      ...(drift > 0 ? { left: '50%' } : { right: '50%' }),
                    }} />}
                    {known && rounded === 0 && <span className="weight-drift-dot" />}
                  </div>
                </div>
              </li>;
            })}
          </ul>
        )}
        {rows.length > 0 && <div className="weight-drift-scale" aria-hidden="true"><span>−{scale.toFixed(1)}%p</span><span>0</span><span>+{scale.toFixed(1)}%p</span></div>}
      </section>
    );
  }

  return (
    <section className="section-card weight-drift-overview is-calm-drift" aria-label="목표 비중 대비 현재 비중 및 행동 가이드">
      <div className="weight-drift-heading">
        <h3>목표 비중 vs 현재 비중 비교</h3>
        <span className="weight-drift-unit">허용 오차 ±2.0%p</span>
      </div>
      <div className="calm-drift-legend" aria-label="괴리도 행동 색상 안내">
        <span className="calm-drift-pill is-under">● 부족 (&lt; −2%p · 매수 우선)</span>
        <span className="calm-drift-pill is-balanced">● 정상 (±2%p 이내 · 균형)</span>
        <span className="calm-drift-pill is-over">● 초과 (&gt; +2%p · 매수 보류)</span>
      </div>
      {rows.length === 0 ? <p className="weight-drift-empty">비중 비교 대상 자산이 없습니다.</p> : (
        <ul className="weight-drift-list">
          {rows.map(item => {
            const drift = Number(item.drift_pct);
            const known = item.drift_pct != null && Number.isFinite(drift);
            const rounded = known ? Number(drift.toFixed(1)) : 0;
            const action = classifyDriftAction(known ? drift : null);
            const evalAmt = Number(item.eval_amount) || 0;
            const targetPct = Number(item.target_weight_pct) || 0;
            const currentPct = Number(item.weight_pct) || 0;
            const diffKrw = totalBaseKrw > 0 && targetPct > 0
              ? Math.round(evalAmt - (totalBaseKrw * targetPct / 100))
              : null;
            const signedDrift = !known
              ? '비중 확인 필요'
              : `${rounded > 0 ? '+' : rounded < 0 ? '−' : ''}${Math.abs(rounded).toFixed(1)}%p`;
            const amountGuide = diffKrw == null
              ? ''
              : diffKrw < 0
                ? ` · 부족 ${formatKRW(Math.abs(diffKrw))}`
                : diffKrw > 0
                  ? ` · 초과 ${formatKRW(diffKrw)}`
                  : '';

            return (
              <li key={item.asset_id || item.group_id} className={`weight-drift-row ${action.actionClass}`}>
                <div className="weight-drift-row-heading">
                  <span className="weight-drift-name">
                    {item.name}
                    <span className={`calm-drift-pill is-${action.status === 'unknown' ? 'over' : action.status}`} style={{ marginLeft: '8px' }}>
                      {action.badge}
                    </span>
                  </span>
                  <strong className="weight-drift-difference">
                    {signedDrift}{amountGuide}
                  </strong>
                </div>

                {/* Target vs Current Weight Comparison Bar (0~100% scale) */}
                <div className="calm-target-compare-track" aria-hidden="true">
                  <div
                    className={`calm-target-compare-fill is-${action.status === 'unknown' ? 'over' : action.status}`}
                    style={{ width: `${Math.min(100, Math.max(0, currentPct))}%` }}
                  />
                  {targetPct > 0 && (
                    <span
                      className="calm-target-marker"
                      style={{ left: `${Math.min(100, Math.max(0, targetPct))}%` }}
                      title={`목표 비중 ${targetPct.toFixed(1)}%`}
                    />
                  )}
                </div>

                <div className="weight-drift-row-chart">
                  <span className="weight-drift-weights">
                    현재 <b>{percent(item.weight_pct)}</b> / 목표 {percent(item.target_weight_pct)}
                  </span>
                  <div className="weight-drift-track" aria-hidden="true">
                    <span className="weight-drift-center" />
                    {known && rounded !== 0 && <span className="weight-drift-fill" style={{
                      width: `${Math.min(50, Math.abs(drift) / scale * 50)}%`,
                      ...(drift > 0 ? { left: '50%' } : { right: '50%' }),
                    }} />}
                    {known && rounded === 0 && <span className="weight-drift-dot" />}
                  </div>
                </div>
              </li>
            );
          })}
        </ul>
      )}
      {rows.length > 0 && <div className="weight-drift-scale" aria-hidden="true"><span>−{scale.toFixed(1)}%p</span><span>목표(0)</span><span>+{scale.toFixed(1)}%p</span></div>}
    </section>
  );
}
