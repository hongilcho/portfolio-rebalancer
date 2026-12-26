/**
 * 핵심 적립 자산 수량 중심 카드 그리드 (CoreAccumulationCards.jsx)
 * ================================================================
 * '매수 가능' 핵심 적립 종목(예: VT, ACE 미국10년국채액티브, KRX 금현물)을
 * 1순위: 보유 수량 (가장 큰 타이포그래피) + 목표 비중 달성 기준 균형 수량 가이드
 * 2순위: 누적 매수원금 & 현재 평가금액
 * 3순위: 무채색 접힘 보조 정보(평가손익 / 배당금 / 총수익률 / 환차 분해)
 * 위계로 렌더링합니다.
 */

import React from 'react';
import { Scale } from 'lucide-react';
import { formatKRW, formatUSD, formatQuantity, formatPercent } from '../../utils/formatters';
import { computeTargetEquilibriumQuantity } from '../../utils/calmMetrics';

export default function CoreAccumulationCards({
  items = [],
  currencyMode = 'KRW',
  allocation = null,
  totalBaseKrw = 0,
}) {
  if (!items || items.length === 0) return null;

  return (
    <div className="core-qty-grid" aria-label="핵심 적립 자산 수량 카드">
      {items.map((item) => {
        const isUs = item.market === 'US';
        const isUsdMode = currencyMode === 'USD' && isUs;
        const unit = item.unit || '주';
        const equilibrium = computeTargetEquilibriumQuantity(item, { allocation, totalBaseKrw });

        const buyDisplay = isUsdMode ? formatUSD(item.buy_amount_usd) : formatKRW(item.buy_amount);
        const evalDisplay = isUsdMode ? formatUSD(item.eval_amount_usd) : formatKRW(item.eval_amount);
        const avgDisplay = isUsdMode ? formatUSD(item.avg_price_usd) : formatKRW(item.avg_price);
        const currDisplay = isUsdMode ? formatUSD(item.current_price_usd) : formatKRW(item.current_price);

        const profitVal = isUsdMode ? (item.profit_usd || 0) : (item.profit_krw || 0);
        const returnVal = isUsdMode ? (item.profit_pct_usd ?? item.profit_pct) : item.profit_pct;
        const profitDisplay = isUsdMode
          ? formatUSD(item.profit_usd, true)
          : `${profitVal > 0 ? '+' : ''}${formatKRW(item.profit_krw)}`;
        const hasDividend = (item.dividend_profit_krw || 0) > 0 || (item.dividend_profit_usd || 0) > 0;

        const eqStatus = equilibrium?.action?.status || 'unknown';
        const barColor = eqStatus === 'under'
          ? 'var(--drift-under)'
          : eqStatus === 'balanced'
            ? 'var(--drift-balanced)'
            : 'var(--drift-over)';

        return (
          <article key={item.asset_id} className="core-qty-card">
            {/* Header: Name, Ticker, Group Badge */}
            <div className="core-qty-card-head">
              <div>
                <div className="core-qty-asset-name">{item.name}</div>
                <div className="core-qty-asset-meta">
                  {item.ticker ? `${item.ticker} · ` : ''}
                  {isUs ? '미국 상장(US)' : '국내(KR)'}
                  {item.weight_pct != null ? ` · 종목 비중 ${Number(item.weight_pct).toFixed(1)}%` : ''}
                </div>
              </div>
              <span
                className="badge"
                style={{
                  background: eqStatus === 'balanced'
                    ? 'var(--drift-balanced-bg)'
                    : eqStatus === 'over'
                      ? 'var(--drift-over-bg)'
                      : 'var(--drift-under-bg)',
                  color: barColor,
                  flexShrink: 0,
                }}
              >
                {item.allocation_group_name || '핵심 적립'}
              </span>
            </div>

            {/* Tier 1: Hero Holding Quantity */}
            <div className="core-qty-hero-row">
              <div className="core-qty-hero" aria-label={`${item.name} 보유 수량`}>
                {formatQuantity(item.quantity, unit)}
              </div>
              <span className="core-qty-hero-caption">보유 수량</span>
            </div>

            {/* Target-Weight Equilibrium Quantity Guide (방안 B) */}
            {equilibrium && (
              <div className="core-milestone-box">
                <div className="core-milestone-head">
                  <span style={{ display: 'inline-flex', alignItems: 'center', gap: '5px', flexWrap: 'wrap' }}>
                    <Scale size={13} />
                    {eqStatus === 'over' ? (
                      <span>
                        목표 비중({equilibrium.targetWeightPct.toFixed(1)}%) 충족 · 균형 기준{' '}
                        <strong>약 {formatQuantity(equilibrium.equilibriumQty, unit)}</strong>
                      </span>
                    ) : (
                      <span>
                        목표 비중({equilibrium.targetWeightPct.toFixed(1)}%) 균형:{' '}
                        <strong>
                          {formatQuantity(equilibrium.currentQty, unit)} / 약 {formatQuantity(equilibrium.equilibriumQty, unit)}
                        </strong>
                      </span>
                    )}
                  </span>
                  <span className={`calm-drift-pill is-${eqStatus === 'unknown' ? 'over' : eqStatus}`}>
                    {eqStatus === 'under'
                      ? `${equilibrium.progressPct.toFixed(0)}% · 매수 우선`
                      : eqStatus === 'balanced'
                        ? '정상 범위'
                        : '매수 보류'}
                  </span>
                </div>

                <div
                  className="core-milestone-track"
                  role="progressbar"
                  aria-label={`${item.name} 목표 비중 균형 수량 달성률`}
                  aria-valuenow={Math.round(equilibrium.progressPct)}
                  aria-valuemin={0}
                  aria-valuemax={100}
                >
                  <div
                    className="core-milestone-fill"
                    style={{
                      width: `${equilibrium.progressPct}%`,
                      background: barColor,
                    }}
                  />
                </div>

                <div style={{ fontSize: '0.73rem', color: 'var(--text-secondary)', lineHeight: 1.45 }}>
                  {eqStatus === 'under' ? (
                    <span>
                      현재 {equilibrium.currentWeightPct.toFixed(1)}% · 균형까지{' '}
                      <strong style={{ color: 'var(--drift-under)' }}>
                        약 +{formatQuantity(Math.max(0, equilibrium.deltaQty), unit)}
                      </strong>{' '}
                      추가 적립 여력 ({formatKRW(Math.max(0, equilibrium.gapKrw))})
                    </span>
                  ) : eqStatus === 'over' ? (
                    <span>
                      현재 {equilibrium.currentWeightPct.toFixed(1)}% (+{Math.abs(equilibrium.driftPct).toFixed(1)}%p 초과) · 매도 없이 타 자산 적립으로 자연 희석
                    </span>
                  ) : equilibrium.deltaQty > 0 ? (
                    <span>
                      현재 {equilibrium.currentWeightPct.toFixed(1)}% (±2%p 정상) · 균형까지 약 +{formatQuantity(equilibrium.deltaQty, unit)} ({formatKRW(Math.max(0, equilibrium.gapKrw))})
                    </span>
                  ) : equilibrium.deltaQty < 0 ? (
                    <span>
                      현재 {equilibrium.currentWeightPct.toFixed(1)}% (±2%p 정상) · 균형 수량 충족 유지 중
                    </span>
                  ) : (
                    <span>
                      현재 {equilibrium.currentWeightPct.toFixed(1)}% · 목표 비중 균형 수량과 일치합니다
                    </span>
                  )}
                </div>
              </div>
            )}

            {/* Tier 2: Cumulative Principal & Current Valuation */}
            <div className="core-qty-tier2">
              <div>
                <div className="core-qty-metric-label">누적 매수원금</div>
                <div className="core-qty-metric-val">{buyDisplay}</div>
                <div className="core-qty-metric-sub">평단 {avgDisplay}</div>
              </div>
              <div>
                <div className="core-qty-metric-label">현재 평가금액</div>
                <div className="core-qty-metric-val">{evalDisplay}</div>
                <div className="core-qty-metric-sub">현재 {currDisplay}</div>
              </div>
            </div>

            {/* Tier 3: Muted / Collapsible P&L, Dividend, FX Detail */}
            <details className="core-qty-tier3">
              <summary>
                <span>손익 · 배당 보조 정보</span>
                <span>
                  {profitDisplay} ({formatPercent(returnVal)}) ▾
                </span>
              </summary>
              <div className="core-qty-tier3-body">
                <div>
                  시세손익: {isUsdMode ? formatUSD(item.eval_profit_usd, true) : formatKRW(item.eval_profit_krw, true)}
                  {' '}({formatPercent(isUsdMode ? (item.eval_profit_pct_usd ?? item.eval_profit_pct) : item.eval_profit_pct)})
                </div>
                {hasDividend && (
                  <div>
                    누적 배당금: +{isUsdMode || isUs ? formatUSD(item.dividend_profit_usd) : formatKRW(item.dividend_profit_krw)}
                    {item.cumulative_dividend > 0
                      ? ` (${unit}당 +${isUsdMode || isUs ? formatUSD(item.cumulative_dividend) : formatKRW(item.cumulative_dividend)})`
                      : ''}
                  </div>
                )}
                {isUs && (
                  <div>
                    매입환율 {formatKRW(item.buy_fx_rate || 0)} · 주가손익{' '}
                    {isUsdMode ? formatUSD(item.profit_usd, true) : formatKRW(item.pure_stock_profit_krw, true)} · 환차손익{' '}
                    {formatKRW(item.fx_profit_krw, true)}
                  </div>
                )}
              </div>
            </details>
          </article>
        );
      })}
    </div>
  );
}
