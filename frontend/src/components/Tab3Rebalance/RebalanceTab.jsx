/**
 * 탭 3. 리밸런싱 전략 컴포넌트 (RebalanceTab.jsx)
 * ===============================================
 * 사용자가 시나리오(신규 자금 투입, 허용 괴리율 기준, 정기 리밸런싱)를 선택하여
 * 리밸런싱 알고리즘을 시뮬레이션하고, 도출된 매매 계획 및 현금 이체 지시서를 확인/실행합니다.
 * 
 * 주요 기능:
 * - 3가지 시나리오 폼 제어:
 *   1. NEW_CASH: 신규 자금(원화) 입력 후 매수 중심 리밸런싱
 *   2. DRIFT: 허용 괴리율(%) 임계치 설정 기반 자동 판정
 *   3. PERIODIC: 정기 비중 재조정
 * - 매매 실행 계획(Trade Plan) 테이블 및 예상 확정 손익 집계
 * - 계좌 간 자금 이동 지시서(Transfer Plan) 및 예수금 원클릭 즉시 반영
 * - 리밸런싱 후 예상 자산 비중 드리프트 바 시뮬레이션
 * 
 * @param {Function} props.onRefresh - 데이터 새로고침 콜백
 * @param {string} props.currentPortfolioId - 현재 작업 중인 포트폴리오 ID
 */

import React, { useState } from 'react';
import { Play, ArrowRightLeft, Trash2, CheckCircle2, AlertCircle } from 'lucide-react';
import { api } from '../../utils/api';
import { formatKRW, formatQuantity, formatPercent } from '../../utils/formatters';
import KoreanNumberInput from '../common/KoreanNumberInput';
import DriftBar from '../common/DriftBar';
import SavedPlans from './SavedPlans';
import PlanSave from './PlanSave';
import AllocationOverview from '../common/AllocationOverview';

export default function RebalanceTab({ currentPortfolioId = 'default',onStartInvestment,groupMode=false }) {
  const [scenario, setScenario] = useState('NEW_CASH');
  const [newCash, setNewCash] = useState(0);
  const [driftThreshold, setDriftThreshold] = useState(5.0);
  const [calculating, setCalculating] = useState(false);
  const [result, setResult] = useState(null);
  const [plansRevision,setPlansRevision]=useState(0);

  const handleCalculate = async () => {
    setCalculating(true);
    setResult(null);
    try {
      const res = await api.calculateRebalance({
        scenario,
        ...(groupMode?{include_deposits:false}:{}),
        new_cash_krw: Number(newCash),
        drift_threshold: Number(driftThreshold),
        portfolio_id: currentPortfolioId || 'default'
      });
      setResult({...res,inputs:{scenario,new_cash_krw:Number(newCash),drift_threshold:Number(driftThreshold),...(groupMode?{include_deposits:false}:{})}});
    } catch (err) {
      setResult({ success: false, message: err.message });
    } finally {
      setCalculating(false);
    }
  };


  return (
    <div>
      {/* 1. Configuration Card */}
      <div className="section-card">
        <div className="section-title">
          <span>⚖️ 리밸런싱 전략 수립</span>
        </div>
        <p style={{ color: 'var(--text-secondary)', fontSize: '0.88rem', marginBottom: '20px' }}>
          현재 자산 상태와 목표 비중을 바탕으로 <strong>구체적인 매매 및 계좌 간 자금 이체 지시서</strong>를 생성합니다.
        </p>

        {/* Scenario Selection */}
        <div className="form-group" style={{ marginBottom: '20px' }}>
          <label className="form-label">리밸런싱 시나리오 선택</label>
          <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '12px' }}>
            <div 
              onClick={() => setScenario('NEW_CASH')}
              style={{
                padding: '16px',
                borderRadius: 'var(--radius-md)',
                cursor: 'pointer',
                border: scenario === 'NEW_CASH' ? '2px solid var(--accent-primary)' : '1px solid var(--border-color)',
                background: scenario === 'NEW_CASH' ? 'rgba(99, 102, 241, 0.15)' : 'var(--bg-card-subtle)',
                transition: 'all 0.15s ease'
              }}
            >
              <div style={{ fontWeight: 700, marginBottom: '4px' }}>💰 신규 자금 투입</div>
              <div style={{ fontSize: '0.82rem', color: 'var(--text-secondary)' }}>
                기존 자산을 매도하지 않고, 새로 넣는 현금만으로 목표 비중에 최대한 가깝게 매수합니다.
              </div>
            </div>

            <div 
              onClick={() => setScenario('DRIFT')}
              style={{
                padding: '16px',
                borderRadius: 'var(--radius-md)',
                cursor: 'pointer',
                border: scenario === 'DRIFT' ? '2px solid var(--accent-primary)' : '1px solid var(--border-color)',
                background: scenario === 'DRIFT' ? 'rgba(99, 102, 241, 0.15)' : 'var(--bg-card-subtle)',
                transition: 'all 0.15s ease'
              }}
            >
              <div style={{ fontWeight: 700, marginBottom: '4px' }}>📉 괴리율 기반 리밸런싱</div>
              <div style={{ fontSize: '0.82rem', color: 'var(--text-secondary)' }}>
                설정한 허용 괴리율을 초과한 자산에 대해 초과분은 매도하고 부족분은 매수합니다.
              </div>
            </div>
          </div>
        </div>

        {/* Condition Inputs */}
        <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '16px', marginBottom: '24px' }}>
          <KoreanNumberInput
            label="신규 투입 현금액"
            value={newCash}
            onChange={setNewCash}
            step={100000}
          />

          <div className="form-group">
            <label className="form-label">
              허용 괴리율 (%) {scenario === 'NEW_CASH' && <span style={{ color: 'var(--text-muted)' }}>(신규투입 모드에서는 비활성화)</span>}
            </label>
            <input
              type="number"
              step="0.5"
              min="0"
              className="input-number"
              value={driftThreshold}
              onChange={(e) => setDriftThreshold(parseFloat(e.target.value) || 0)}
              disabled={scenario === 'NEW_CASH'}
            />
          </div>
        </div>

        {groupMode&&<p className="history-muted">자산군 비중과 리밸런싱은 항상 예금을 제외해 계산합니다.</p>}
        {/* Calculate Button */}
        <button 
          className="btn btn-primary btn-block"
          style={{ padding: '14px', fontSize: '1rem' }}
          onClick={handleCalculate}
          disabled={calculating}
        >
          <Play size={18} />
          {calculating ? '실시간 시세 반영 및 최적 매매 경로 계산 중...' : '🚀 리밸런싱 전략 계산하기'}
        </button>
      </div>

      {/* 2. Calculation Results Section */}
      {result && (
        <div className="section-card">
          <div className="section-title">
            <span>📋 리밸런싱 실행 지시서</span>
            <button 
              className="btn btn-secondary btn-sm"
              onClick={() => setResult(null)}
            >
              <Trash2 size={14} /> 계산 결과 지우기
            </button>
          </div>

          {result.allocation&&<>
            <AllocationOverview data={result.allocation} title="리밸런싱 후 예상 자산군 비중"/>
            {result.warnings?.length>0&&<details open><summary>목표비중에 도달하지 못한 항목</summary>
              {result.warnings.map(message=><p key={message} className="history-muted">{message}</p>)}
            </details>}
          </>}
          {!result.success ? (
            <div className="alert-banner alert-danger">
              <AlertCircle size={18} />
              <span>{result.message}</span>
            </div>
          ) : result.trade_plan?.length === 0 && result.transfer_plan?.length === 0 ? (
            <div className="alert-banner alert-success">
              <CheckCircle2 size={18} />
              <span>{result.message}</span>
            </div>
          ) : (
            <div>
              {/* 1️⃣ Cash Transfer Plan */}
              <div style={{ marginBottom: '28px' }}>
                <h4 style={{ fontSize: '1.05rem', fontWeight: 700, marginBottom: '12px', display: 'flex', alignItems: 'center', gap: '8px' }}>
                  <ArrowRightLeft size={18} color="var(--accent-primary)" />
                  1️⃣ 자금 이체 지시서
                </h4>

                {result.transfer_plan && result.transfer_plan.length > 0 ? (
                  <div>
                    <div style={{ display: 'flex', flexDirection: 'column', gap: '8px', marginBottom: '16px' }}>
                      {result.transfer_plan.map((tr, idx) => (
                        <div 
                          key={idx}
                          className={`alert-banner ${tr.type === 'DEPOSIT' ? 'alert-info' : 'alert-success'}`}
                          style={{ margin: 0 }}
                        >
                          <span>{tr.type === 'DEPOSIT' ? '📥' : '✔️'} {tr.msg}</span>
                        </div>
                      ))}
                    </div>

                    <p>이체 지시서는 계획입니다. 실제 이체 후 5번 탭에서 입출금·계좌 이체를 기록해주세요.</p>
                  </div>
                ) : (
                  <p style={{ color: 'var(--text-secondary)', fontSize: '0.9rem' }}>
                    필요한 자금 이체가 없습니다.
                  </p>
                )}
              </div>

              {/* 2️⃣ Trade Orders Plan */}
              <div style={{ marginBottom: '28px' }}>
                <h4 style={{ fontSize: '1.05rem', fontWeight: 700, marginBottom: '12px', display: 'flex', alignItems: 'center', gap: '8px' }}>
                  📊 2️⃣ 매매 지시서
                </h4>

                {/* 매도 발생 시 예상 확정(실현) 손익 요약 카드 (대한민국 관례: 이익=빨간색, 손실=파란색) */}
                {result.realized_summary?.has_sell && (
                  <div style={{
                    background: 'var(--bg-surface)',
                    border: '1px solid var(--border-color)',
                    borderRadius: 'var(--radius-md)',
                    padding: '18px 20px',
                    marginBottom: '16px',
                    boxShadow: 'var(--shadow-sm)'
                  }}>
                    <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: '14px' }}>
                      <span style={{ fontSize: '0.96rem', fontWeight: 700, display: 'flex', alignItems: 'center', gap: '8px' }}>
                        <span>💡 과비중 매도에 따른 예상 확정(실현) 손익 요약</span>
                      </span>
                      <span className="badge" style={{ background: 'var(--bg-card-subtle)', color: 'var(--text-secondary)', fontSize: '0.8rem' }}>
                        매도 종목 {result.realized_summary.sell_count}건
                      </span>
                    </div>

                    <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(200px, 1fr))', gap: '12px' }}>
                      <div style={{ background: 'var(--bg-card-subtle)', padding: '12px 16px', borderRadius: 'var(--radius-sm)' }}>
                        <div style={{ fontSize: '0.78rem', color: 'var(--text-secondary)', marginBottom: '4px' }}>총 매도 예정액</div>
                        <div style={{ fontSize: '1.15rem', fontWeight: 700 }}>{formatKRW(result.realized_summary.total_sell_amount)}</div>
                      </div>

                      <div style={{ background: 'var(--bg-card-subtle)', padding: '12px 16px', borderRadius: 'var(--radius-sm)' }}>
                        <div style={{ fontSize: '0.78rem', color: 'var(--text-secondary)', marginBottom: '4px' }}>매도 종목 매입 원금</div>
                        <div style={{ fontSize: '1.15rem', fontWeight: 700 }}>{formatKRW(result.realized_summary.total_cost_basis)}</div>
                      </div>

                      <div style={{ background: 'var(--bg-card-subtle)', padding: '12px 16px', borderRadius: 'var(--radius-sm)' }}>
                        <div style={{ fontSize: '0.78rem', color: 'var(--text-secondary)', marginBottom: '4px' }}>총 예상 확정 손익</div>
                        <div style={{
                          fontSize: '1.15rem',
                          fontWeight: 800,
                          color: result.realized_summary.total_realized_profit > 0 
                            ? 'var(--color-profit)' 
                            : result.realized_summary.total_realized_profit < 0 
                            ? 'var(--color-loss)' 
                            : 'var(--text-secondary)'
                        }}>
                          {result.realized_summary.total_realized_profit > 0 ? '+' : ''}
                          {formatKRW(result.realized_summary.total_realized_profit)}
                        </div>
                      </div>

                      <div style={{ background: 'var(--bg-card-subtle)', padding: '12px 16px', borderRadius: 'var(--radius-sm)' }}>
                        <div style={{ fontSize: '0.78rem', color: 'var(--text-secondary)', marginBottom: '4px' }}>예상 확정 수익률</div>
                        <div style={{
                          fontSize: '1.15rem',
                          fontWeight: 800,
                          color: result.realized_summary.total_realized_profit > 0 
                            ? 'var(--color-profit)' 
                            : result.realized_summary.total_realized_profit < 0 
                            ? 'var(--color-loss)' 
                            : 'var(--text-secondary)'
                        }}>
                          {formatPercent(result.realized_summary.total_realized_return_pct)}
                        </div>
                      </div>
                    </div>
                  </div>
                )}

                {result.fee_summary && <p className="fee-trade-summary">예상 거래 수수료 합계 {formatKRW(result.fee_summary.estimated_fee_krw)} · 매도 세금 별도{result.fee_summary.unconfigured_count>0?` · 요율 미설정 ${result.fee_summary.unconfigured_count}건 제외`:''} · 투자 실행의 자금 준비에 반영합니다.</p>}
                {result.trade_plan && result.trade_plan.length > 0 ? (
                  <div className="table-container">
                    <table className="custom-table">
                      <thead>
                        <tr>
                          <th>계좌</th>
                          <th>구분</th>
                          <th>자산명</th>
                          <th>수량</th>
                          <th>평단가</th>
                          <th>예상 체결가</th>
                          <th>총 매매액</th>
                          <th>예상 확정손익</th>
                        </tr>
                      </thead>
                      <tbody>
                        {result.trade_plan.map((t, idx) => {
                          const isBuy = t.type === 'BUY';
                          const isSell = t.type === 'SELL';
                          const profitKrw = t.realized_profit_krw || 0;
                          const profitPct = t.realized_profit_pct || 0;
                          const isProfit = profitKrw > 0;
                          const isLoss = profitKrw < 0;

                          return (
                            <tr key={idx}>
                              <td style={{ fontWeight: 600 }}>{t.account_alias}</td>
                              <td>
                                <span 
                                  className="badge" 
                                  style={{ 
                                    fontSize: '0.82rem',
                                    fontWeight: 700,
                                    background: isBuy ? 'rgba(59, 130, 246, 0.15)' : 'rgba(239, 68, 68, 0.15)',
                                    color: isBuy ? '#3B82F6' : '#EF4444',
                                    border: isBuy ? '1px solid rgba(59, 130, 246, 0.3)' : '1px solid rgba(239, 68, 68, 0.3)'
                                  }}
                                >
                                  {isBuy ? '매수' : '매도'}
                                </span>
                              </td>
                              <td style={{ fontWeight: 600 }}>{t.asset_name}</td>
                              <td>{formatQuantity(t.qty)}</td>
                              <td>{isSell ? formatKRW(t.avg_price) : '-'}</td>
                              <td>{formatKRW(t.price)}</td>
                              <td style={{ fontWeight: 700 }}>{formatKRW(t.total_krw)}</td>
                              <td>
                                {isSell ? (
                                  <span 
                                    style={{
                                      fontWeight: 700,
                                      color: isProfit ? 'var(--color-profit)' : isLoss ? 'var(--color-loss)' : 'var(--text-muted)'
                                    }}
                                  >
                                    {isProfit ? '+' : ''}{formatKRW(profitKrw)} ({formatPercent(profitPct)})
                                  </span>
                                ) : (
                                  <span style={{ color: 'var(--text-muted)' }}>-</span>
                                )}
                              </td>
                            </tr>
                          );
                        })}
                      </tbody>
                    </table>
                  </div>
                ) : (
                  <p style={{ color: 'var(--text-secondary)', fontSize: '0.9rem' }}>
                    필요한 매매가 없습니다.
                  </p>
                )}
              </div>

              {/* 3️⃣ Projected Simulation Table */}
              <div>
                <h4 style={{ fontSize: '1.05rem', fontWeight: 700, marginBottom: '12px' }}>
                  📈 3️⃣ 리밸런싱 후 예상 포트폴리오 비중
                </h4>

                <div className="table-container">
                  <table className="custom-table">
                    <thead>
                      <tr>
                        <th>자산명</th>
                        <th>최종 수량</th>
                        <th>예상 평가액</th>
                        <th style={{ textAlign: 'center' }}>{result.allocation?'개별 목표':'목표 비중(%)'}</th>
                        <th style={{ textAlign: 'center' }}>예상 비중(%)</th>
                        <th style={{ textAlign: 'center', width: '220px' }}>괴리율(%)</th>
                      </tr>
                    </thead>
                    <tbody>
                      {result.simulated_assets?.map((s) => {
                        const finalQty = s.current_qty + s.qty_diff;
                        const hasDiff = s.qty_diff !== 0;
                        const isPlus = s.qty_diff > 0;
                        const incRebal = s.include_in_rebalance !== false;

                        return (
                          <tr key={s.asset_id} style={!incRebal ? { opacity: 0.75 } : {}}>
                            <td style={{ fontWeight: 600 }}>
                              {s.asset_name}
                              {!incRebal && (
                                <span className="badge" style={{ marginLeft: '6px', fontSize: '0.72rem', padding: '2px 6px', background: 'rgba(156, 163, 175, 0.2)', color: 'var(--text-muted)' }}>
                                  비중 제외
                                </span>
                              )}
                            </td>
                            <td>
                              {formatQuantity(finalQty)}{' '}
                              {hasDiff && (
                                <span style={{ color: isPlus ? 'var(--color-profit)' : 'var(--color-loss)', fontWeight: 700 }}>
                                  ({isPlus ? '+' : ''}{s.qty_diff.toFixed(0)})
                                </span>
                              )}
                            </td>
                            <td>{formatKRW(s.projected_val)}</td>
                            <td style={{ textAlign: 'center', color: 'var(--text-secondary)' }}>
                              {result.allocation?'자산군에서 관리':incRebal ? `${s.target_weight.toFixed(1)}%` : '-'}
                            </td>
                            <td style={{ textAlign: 'center', fontWeight: 700 }}>
                              {incRebal ? `${s.projected_weight.toFixed(1)}%` : '-'}
                            </td>
                            <td>
                              {result.allocation?'—':incRebal ? (
                                <DriftBar drift={s.drift} scaleMax={result.scale_max} />
                              ) : (
                                <div style={{ textAlign: 'center', fontSize: '0.8rem', color: 'var(--text-muted)' }}>
                                  포트폴리오 비중 제외 자산
                                </div>
                              )}
                            </td>
                          </tr>
                        );
                      })}
                      {/* Total Row */}
                      <tr className="total-row">
                        <td>총합</td>
                        <td>-</td>
                        <td>{formatKRW(result.total_sim)}</td>
                        <td style={{ textAlign: 'center' }}>100.0%</td>
                        <td style={{ textAlign: 'center' }}>100.0%</td>
                        <td>-</td>
                      </tr>
                    </tbody>
                  </table>
                </div>
              </div>
            </div>
          )}
        </div>
      )}
      <PlanSave portfolioId={currentPortfolioId} result={result} onStartInvestment={onStartInvestment} onSaved={()=>setPlansRevision(n=>n+1)}/>
      <SavedPlans portfolioId={currentPortfolioId} onStartInvestment={onStartInvestment} revision={plansRevision}/>
    </div>
  );
}
