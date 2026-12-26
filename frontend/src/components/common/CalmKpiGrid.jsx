/**
 * 적립식 모드 대표 4종 KPI 요약 카드 (CalmKpiGrid.jsx)
 * ====================================================
 * 단기 손익 대신 투자자가 통제 가능한 4대 핵심 지표에 첫 시선을 고정합니다:
 * 1) 누적 투입 원금 (+ 올해 계좌 누적 납입·운용원금)
 * 2) 총 평가금액 (+ 통화별 요약 및 무채색 보조 손익/배당)
 * 3) 올해 절세 계좌 한도 달성률 (ISA · 연금저축 · IRP 프로그레스 바)
 * 4) 다음 최우선 매수 자산 (목표 비중 대비 부족 금액 최대 자산군/종목)
 */

import React from 'react';
import { ArrowRight } from 'lucide-react';
import { formatKRW, formatUSD, formatPercent } from '../../utils/formatters';

export default function CalmKpiGrid({
  currencyMode = 'KRW',
  principalKrw = 0,
  evalKrw = 0,
  netAssetKrw = null,
  cashKrw = 0,
  profitKrw = 0,
  returnPct = 0,
  dividendKrw = 0,
  dualSummary = null,
  taxSummary = null,
  priorityBuy = null,
  includeDepositsLabel = '',
  onActionPriority = null,
  priorityActionLabel = '리밸런싱 가이드',
}) {
  const showDual = currencyMode === 'USD' && dualSummary;

  return (
    <section className="calm-kpi-grid" aria-label="적립식 핵심 요약 지표">
      {/* 1) 누적 투입 원금 */}
      <article className="calm-kpi-card">
        <div className="calm-kpi-eyebrow">
          <span>1. 누적 투입 원금 {includeDepositsLabel}</span>
          <span className="badge" style={{ background: 'var(--bg-surface)', color: 'var(--text-secondary)' }}>
            통제 지표
          </span>
        </div>
        {showDual ? (
          <div>
            <div className="calm-kpi-number">{formatUSD(dualSummary.usdBuy)}</div>
            <div className="calm-kpi-sub" style={{ marginTop: '4px', fontWeight: 600 }}>
              + 원화 원금 {formatKRW(dualSummary.krwBuy)}
            </div>
          </div>
        ) : (
          <div className="calm-kpi-number">{formatKRW(principalKrw)}</div>
        )}
        <div className="calm-kpi-sub">
          {taxSummary && taxSummary.totalDepositedTaxKrw > 0 ? (
            <div>올해 절세계좌 누적 납입: <strong>{formatKRW(taxSummary.totalDepositedTaxKrw)}</strong></div>
          ) : taxSummary && taxSummary.totalPrincipalKrw > 0 ? (
            <div>계좌 누적 운용원금: <strong>{formatKRW(taxSummary.totalPrincipalKrw)}</strong></div>
          ) : (
            <div>보유자산 매입원가 합계 (예수금 제외)</div>
          )}
          {cashKrw > 0 && (
            <div className="calm-kpi-muted-pnl">대기 예수금 {formatKRW(cashKrw)} 별도</div>
          )}
        </div>
      </article>

      {/* 2) 총 평가금액 */}
      <article className="calm-kpi-card">
        <div className="calm-kpi-eyebrow">
          <span>2. 총 평가금액</span>
          {netAssetKrw != null && Math.round(netAssetKrw) !== Math.round(evalKrw) && (
            <span className="badge" style={{ background: 'var(--bg-surface)', color: 'var(--text-secondary)' }}>
              순자산 {formatKRW(netAssetKrw)}
            </span>
          )}
        </div>
        {showDual ? (
          <div>
            <div className="calm-kpi-number">{formatUSD(dualSummary.usdEval)}</div>
            <div className="calm-kpi-sub" style={{ marginTop: '4px', fontWeight: 600 }}>
              + 원화 평가 {formatKRW(dualSummary.krwEval)}
            </div>
          </div>
        ) : (
          <div className="calm-kpi-number">{formatKRW(evalKrw)}</div>
        )}
        <div className="calm-kpi-sub">
          {dualSummary && currencyMode !== 'USD' && (dualSummary.usdEval > 0 || dualSummary.krwEval > 0) && (
            <div>
              외화 {formatUSD(dualSummary.usdEval)} · 원화 {formatKRW(dualSummary.krwEval)}
            </div>
          )}
          <div className="calm-kpi-muted-pnl">
            보조 손익 {profitKrw > 0 ? '+' : ''}{formatKRW(profitKrw)} ({formatPercent(returnPct)})
            {dividendKrw > 0 ? ` · 배당 +${formatKRW(dividendKrw)}` : ''}
          </div>
        </div>
      </article>

      {/* 3) 올해 절세 계좌 한도 달성률 */}
      <article className="calm-kpi-card">
        <div className="calm-kpi-eyebrow">
          <span>3. 올해 절세 계좌 한도 달성률</span>
          {taxSummary?.hasTaxAccounts && (
            <span className="badge" style={{ background: 'var(--drift-balanced-bg)', color: 'var(--drift-balanced)' }}>
              {taxSummary.items.length}개 계좌
            </span>
          )}
        </div>

        {taxSummary?.hasTaxAccounts ? (
          <>
            <div style={{ display: 'flex', alignItems: 'baseline', justifyContent: 'space-between', gap: '8px', flexWrap: 'wrap' }}>
              <div className="calm-kpi-number">{taxSummary.overallPct.toFixed(1)}%</div>
              <span className="calm-kpi-sub">
                잔여 {formatKRW(taxSummary.remainingTotalKrw)}
              </span>
            </div>
            <div className="calm-tax-list">
              {taxSummary.items.map((item) => (
                <div key={item.id} className="calm-tax-row">
                  <div className="calm-tax-row-head">
                    <span>
                      <strong>{item.label}</strong>
                      {item.alias && item.alias !== item.label ? ` (${item.alias})` : ''}
                    </span>
                    <span>
                      {item.exhausted
                        ? '한도 완료 (100%)'
                        : `${item.pct.toFixed(0)}% · ${formatKRW(item.depositedKrw)}`}
                    </span>
                  </div>
                  <div className="calm-tax-track" role="progressbar" aria-label={`${item.label} 납입 달성률`} aria-valuenow={Math.round(item.pct)} aria-valuemin={0} aria-valuemax={100}>
                    <div
                      className={`calm-tax-fill ${item.exhausted || item.pct >= 100 ? 'is-complete' : ''}`}
                      style={{ width: `${Math.min(100, item.pct)}%` }}
                    />
                  </div>
                </div>
              ))}
            </div>
          </>
        ) : (
          <>
            <div className="calm-kpi-number" style={{ fontSize: '1.18rem', color: 'var(--text-secondary)' }}>
              일반 · 유동성 포트폴리오
            </div>
            <div className="calm-kpi-sub">
              이 화면에 연결된 ISA·연금저축·IRP 절세 한도 계좌가 없습니다.
              {cashKrw > 0 ? ` (가용 예수금 ${formatKRW(cashKrw)})` : ''}
            </div>
          </>
        )}
      </article>

      {/* 4) 다음 최우선 매수 자산 */}
      <article className="calm-kpi-card">
        <div className="calm-kpi-eyebrow">
          <span>4. 다음 최우선 매수 자산</span>
          {priorityBuy?.primary && (
            <span className={`calm-drift-pill is-${priorityBuy.hasShortfall ? 'under' : 'balanced'}`}>
              {priorityBuy.hasShortfall ? '매수 우선' : '균형 유지'}
            </span>
          )}
        </div>

        {priorityBuy?.primary ? (
          priorityBuy.hasShortfall ? (
            <>
              <div>
                <div className="calm-priority-target">{priorityBuy.primary.name}</div>
                <div className="calm-priority-amount" style={{ marginTop: '4px' }}>
                  부족 금액 {formatKRW(priorityBuy.primary.shortfallKrw)}
                </div>
              </div>
              <div className="calm-kpi-sub">
                <div>
                  현재 {priorityBuy.primary.currentWeightPct.toFixed(1)}% / 목표 {priorityBuy.primary.targetWeightPct.toFixed(1)}%
                  {' '}({priorityBuy.primary.driftPct > 0 ? '+' : ''}{priorityBuy.primary.driftPct.toFixed(1)}%p)
                </div>
                {priorityBuy.primary.buyableNames?.length > 0 && (
                  <div className="calm-kpi-muted-pnl">
                    적립 종목: {priorityBuy.primary.buyableNames.join(', ')}
                  </div>
                )}
                {onActionPriority && (
                  <button
                    type="button"
                    className="btn btn-secondary btn-sm"
                    onClick={onActionPriority}
                    style={{ marginTop: '6px', padding: '4px 10px', fontSize: '0.75rem' }}
                  >
                    <span>{priorityActionLabel}</span>
                    <ArrowRight size={12} />
                  </button>
                )}
              </div>
            </>
          ) : (
            <>
              <div className="calm-priority-target is-balanced">목표 비중 균형 유지 중</div>
              <div className="calm-kpi-sub">
                모든 목표 자산군이 정상 허용 범위(±2.0%p) 안에 있습니다. 정기 적립 일정에 맞춰 분할 매수하세요.
              </div>
            </>
          )
        ) : (
          <>
            <div className="calm-kpi-number" style={{ fontSize: '1.15rem', color: 'var(--text-secondary)' }}>
              목표 비중 미설정
            </div>
            <div className="calm-kpi-sub">
              목표 비중을 설정하면 부족 금액이 가장 큰 다음 매수 자산을 자동으로 안내합니다.
            </div>
          </>
        )}
      </article>
    </section>
  );
}
