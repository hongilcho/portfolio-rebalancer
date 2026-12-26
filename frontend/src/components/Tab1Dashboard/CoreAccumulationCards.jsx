/**
 * 핵심 적립 자산 수량 중심 카드 그리드 (CoreAccumulationCards.jsx)
 * ================================================================
 * 스마트폰 환경에서도 한눈에 읽히도록 정보 밀도를 정돈한 수량 중심 카드입니다.
 * 1순위: 보유 수량 (큰 숫자) + 단일 행 상태 배지 (매수 우선 / 정상 범위 / 매수 보류)
 * 2순위: 목표 비중 기준 균형 수량 요약 (짧은 핵심 문구 1줄 + 프로그레스 바 + 보조 1줄)
 * 3순위: 누적 매수원금 & 현재 평가금액
 * 4순위: 무채색 접힘 보조 정보 (평가손익 / 배당금 / 총수익률 / 환차 분해)
 */

import React from 'react';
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
        const statusPillText = eqStatus === 'under'
          ? '매수 우선'
          : eqStatus === 'balanced'
            ? '정상 범위'
            : '매수 보류';

        return (
          <article key={item.asset_id} className="core-qty-card">
            {/* Header: Name, Ticker, Group Tag */}
            <div className="core-qty-card-head">
              <div>
                <div className="core-qty-asset-name">{item.name}</div>
                <div className="core-qty-asset-meta">
                  {item.ticker ? `${item.ticker} · ` : ''}
                  {isUs ? 'US' : 'KR'}
                  {item.weight_pct != null ? ` · 비중 ${Number(item.weight_pct).toFixed(1)}%` : ''}
                </div>
              </div>
              <span
                className="badge"
                style={{
                  background: 'var(--bg-card-subtle)',
                  color: 'var(--text-secondary)',
                  border: '1px solid var(--border-color)',
                  whiteSpace: 'nowrap',
                  flexShrink: 0,
                }}
              >
                {item.allocation_group_name || '핵심 적립'}
              </span>
            </div>

            {/* Tier 1: Hero Holding Quantity + Single-Line Status Pill */}
            <div className="core-qty-hero-row">
              <div className="core-qty-hero-group">
                <div className="core-qty-hero" aria-label={`${item.name} 보유 수량`}>
                  {formatQuantity(item.quantity, unit)}
                </div>
                <span className="core-qty-hero-caption">보유</span>
              </div>
              {equilibrium && (
                <span className={`calm-drift-pill is-${eqStatus === 'unknown' ? 'over' : eqStatus}`}>
                  {statusPillText}
                </span>
              )}
            </div>

            {/* Target-Weight Equilibrium Guide (Mobile-First Clean 2-Line Layout) */}
            {equilibrium && (
              <div className="core-eq-box">
                <div className="core-eq-top">
                  <span className="core-eq-primary">
                    {eqStatus === 'under' ? (
                      <>
                        목표 {equilibrium.targetWeightPct.toFixed(0)}%까지{' '}
                        <strong style={{ color: 'var(--drift-under)' }}>
                          약 +{formatQuantity(Math.max(0, equilibrium.deltaQty), unit)}
                        </strong>
                      </>
                    ) : eqStatus === 'over' ? (
                      <>목표 {equilibrium.targetWeightPct.toFixed(0)}% 충족</>
                    ) : (
                      <>목표 {equilibrium.targetWeightPct.toFixed(0)}% 균형 유지</>
                    )}
                  </span>
                  <span className="core-eq-ratio">
                    균형 약 {formatQuantity(equilibrium.equilibriumQty, unit)}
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

                <div className="core-eq-note">
                  {eqStatus === 'under' ? (
                    <>현재 {equilibrium.currentWeightPct.toFixed(1)}% · 부족 {formatKRW(Math.max(0, equilibrium.gapKrw))}</>
                  ) : eqStatus === 'over' ? (
                    <>현재 {equilibrium.currentWeightPct.toFixed(1)}% (+{Math.abs(equilibrium.driftPct).toFixed(1)}%p) · 신규 적립으로 자연 희석</>
                  ) : equilibrium.deltaQty > 0 ? (
                    <>현재 {equilibrium.currentWeightPct.toFixed(1)}% (±2%p 이내) · 균형까지 약 +{formatQuantity(equilibrium.deltaQty, unit)}</>
                  ) : (
                    <>현재 {equilibrium.currentWeightPct.toFixed(1)}% (±2%p 이내) · 정기 적립 유지</>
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
                <span style={{ whiteSpace: 'nowrap' }}>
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
