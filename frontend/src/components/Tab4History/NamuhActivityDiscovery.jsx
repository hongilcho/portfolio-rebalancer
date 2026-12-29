import React, { useMemo, useRef, useState } from 'react';
import { Search, CheckCircle2, EyeOff, RotateCcw, ArrowRight } from 'lucide-react';
import { api } from '../../utils/api';
import { formatKRW, formatUSD } from '../../utils/formatters';
import { singleSubmission } from '../../utils/bookkeepingRequest';
import { requireFeeProtocol } from '../../utils/tradingFees';
import {
  applyCounterpartyAccount,
  hydrateCandidate,
  kindBadgeLabel,
  kindBadgeTone,
  peerAccountIdOf,
  previewSelectedCandidates,
  validateCandidateForCommit,
} from '../../utils/namuhActivitySync';

const PERIOD_OPTIONS = [
  { id: '1', label: '당일', days: 1 },
  { id: '3', label: '최근 3일', days: 3 },
  { id: '7', label: '최근 7일', days: 7 },
];

export default function NamuhActivityDiscovery({
  portfolioId,
  accounts = [],
  disabled = false,
  onBusyChange,
  onChanged,
  onOpenKakaoPaste,
}) {
  const submitLock = useRef(false);
  const [periodPreset, setPeriodPreset] = useState('1');
  const [scope, setScope] = useState('all');
  const [discovering, setDiscovering] = useState(false);
  const [committing, setCommitting] = useState(false);
  const [discoveryData, setDiscoveryData] = useState(null);
  const [rows, setRows] = useState([]);
  const [showAllStatuses, setShowAllStatuses] = useState(false);
  const [errorMessage, setErrorMessage] = useState('');
  const [statusMessage, setStatusMessage] = useState('');
  const [batchRequestIds, setBatchRequestIds] = useState({});

  const busy = discovering || committing;

  const setWritingBusy = (val, writing = val) => {
    onBusyChange?.(val, writing);
  };

  const runDiscovery = async (event) => {
    if (event) event.preventDefault();
    if (busy || disabled) return;
    setDiscovering(true);
    setWritingBusy(true, false);
    setErrorMessage('');
    setStatusMessage('');
    try {
      const preset = PERIOD_OPTIONS.find((p) => p.id === periodPreset) || PERIOD_OPTIONS[0];
      const targetPortfolio = scope === 'all' ? 'all' : portfolioId;
      const res = await api.discoverNamuhActivities({
        portfolio_id: targetPortfolio,
        days: preset.days,
      });
      setDiscoveryData(res);
      const hydrated = (res.candidates || []).map(hydrateCandidate);
      setRows(hydrated);
      setBatchRequestIds({});
      const unrec = res.counts?.unrecorded || 0;
      const dup = res.counts?.possible_duplicate || 0;
      if (unrec === 0 && dup === 0) {
        setStatusMessage(`탐색 완료 (${res.start_date} ~ ${res.end_date}): 새로 반영할 미반영 거래가 없습니다.`);
      } else {
        setStatusMessage(`탐색 완료 (${res.start_date} ~ ${res.end_date}): 미반영 ${unrec}건${dup ? ` · 유사기록 확인 ${dup}건` : ''}을 시간순으로 정렬했습니다.`);
      }
    } catch (err) {
      setErrorMessage(err.message || '나무 거래내역 탐색 중 오류가 발생했습니다.');
    } finally {
      setDiscovering(false);
      setWritingBusy(false, false);
    }
  };

  const allTransferAccounts = useMemo(() => {
    if (discoveryData?.accounts?.length) return discoveryData.accounts;
    return accounts;
  }, [discoveryData, accounts]);

  const quickTransferTargets = useMemo(() => {
    return allTransferAccounts.filter((a) =>
      ['ISA', '연금저축계좌', 'IRP', '연금', 'PENSION'].includes(String(a.account_type || ''))
    );
  }, [allTransferAccounts]);

  const updateRow = (id, patchOrFn) => {
    setRows((prev) =>
      prev.map((r) => {
        if (r.id !== id) return r;
        const next = typeof patchOrFn === 'function' ? patchOrFn(r) : { ...r, ...patchOrFn };
        return next;
      })
    );
    setBatchRequestIds({});
  };

  const visibleRows = useMemo(() => {
    return rows.filter((r) => {
      if (showAllStatuses) return true;
      return r.status !== 'ALREADY_RECORDED' && r.status !== 'DISMISSED';
    });
  }, [rows, showAllStatuses]);

  const actionableVisibleRows = useMemo(
    () => visibleRows.filter((r) => r.actionable && r.status !== 'ALREADY_RECORDED' && r.status !== 'DISMISSED'),
    [visibleRows]
  );

  const selectedRows = useMemo(
    () => rows.filter((r) => r.selected && r.actionable && r.status !== 'ALREADY_RECORDED' && r.status !== 'DISMISSED'),
    [rows]
  );

  const preview = useMemo(
    () => previewSelectedCandidates(selectedRows, discoveryData),
    [selectedRows, discoveryData]
  );

  const toggleSelectAll = () => {
    const allSelected = actionableVisibleRows.length > 0 && actionableVisibleRows.every((r) => r.selected);
    const targetIds = new Set(actionableVisibleRows.map((r) => r.id));
    setRows((prev) =>
      prev.map((r) => (targetIds.has(r.id) ? { ...r, selected: !allSelected } : r))
    );
  };

  const handleDismiss = async (row) => {
    if (busy || disabled) return;
    setErrorMessage('');
    try {
      const peerId = !row.external ? peerAccountIdOf(row) : '';
      const peerAcc = allTransferAccounts.find((a) => String(a.id) === String(peerId));
      await api.dismissNamuhActivities([
        {
          portfolio_id: row.portfolio_id,
          account_id: row.account_id,
          fingerprint: row.fingerprint,
          event_date: row.event_date,
          kind: row.kind,
          summary: { label: row.summary_label, asset: row.asset_name || '', krw: row.krwAmount, usd: row.usdAmount },
          paired_account_id: row.paired && peerId ? String(peerId) : null,
          paired_portfolio_id: row.paired && peerAcc ? String(peerAcc.portfolio_id) : null,
          paired_fingerprint: row.paired_fingerprint || null,
        },
      ]);
      setRows((prev) =>
        prev.map((r) => (r.id === row.id ? { ...r, status: 'DISMISSED', selected: false } : r))
      );
      setStatusMessage(`${row.account_alias} · ${row.summary_label} 항목을 무시 목록에 저장했습니다.`);
    } catch (err) {
      setErrorMessage(err.message || '무시 처리에 실패했습니다.');
    }
  };

  const handleRestore = async (row) => {
    if (busy || disabled) return;
    setErrorMessage('');
    try {
      await api.restoreNamuhActivity({
        portfolio_id: row.portfolio_id,
        account_id: row.account_id,
        fingerprint: row.fingerprint,
      });
      setRows((prev) =>
        prev.map((r) => (r.id === row.id ? { ...r, status: 'UNRECORDED', selected: true } : r))
      );
      setStatusMessage('무시 해제했습니다. 내용을 확인한 뒤 승인할 수 있습니다.');
    } catch (err) {
      setErrorMessage(err.message || '무시 해제에 실패했습니다.');
    }
  };

  const commitRows = async (targetRows) => {
    if (!targetRows.length || !discoveryData) return;
    return singleSubmission(submitLock, async () => {
      const localPreview = previewSelectedCandidates(targetRows, discoveryData);
      if (localPreview.errors.length > 0) {
        setErrorMessage(localPreview.errors[0]);
        return;
      }
      setCommitting(true);
      setWritingBusy(true, true);
      setErrorMessage('');
      setStatusMessage('');

      const liveBalances = {};
      let committedCount = 0;
      const committedRowIds = new Set();
      const affectedPerformancePortfolios = new Set();

      try {
        await requireFeeProtocol(api, allTransferAccounts);
        const caps = await api.getBookkeepingCapabilities();
        if (!caps.namuh_activity_sync_protocol) {
          throw new Error('나무 미반영 거래 승인 백엔드를 먼저 배포해주세요.');
        }

        const nextReqIds = { ...batchRequestIds };
        for (const batch of localPreview.batches) {
          const reqKey = `${batch.portfolioId}:${batch.sourceRows.map((r) => r.id).join(',')}`;
          if (!nextReqIds[reqKey]) nextReqIds[reqKey] = crypto.randomUUID();
          setBatchRequestIds({ ...nextReqIds });

          const adjustedExpected = { ...batch.expectedCash };
          for (const [aid, bal] of Object.entries(liveBalances)) {
            if (adjustedExpected[aid]) {
              adjustedExpected[aid] = {
                deposit_krw: Number(bal.deposit_krw),
                deposit_usd: Number(bal.deposit_usd),
              };
            }
          }

          const result = await api.commitNhNotices(batch.portfolioId, {
            request_id: nextReqIds[reqKey],
            confirmed: true,
            expected_cash: adjustedExpected,
            rows: batch.apiRows,
          });

          if (result?.balances) {
            for (const [aid, bal] of Object.entries(result.balances)) {
              liveBalances[aid] = bal;
            }
          }
          (result?.performance_portfolios || []).forEach((p) => affectedPerformancePortfolios.add(p));
          batch.sourceRows.forEach((r) => committedRowIds.add(r.id));
          committedCount += batch.sourceRows.length;
        }

        // Update local discovery snapshot balances & mark committed rows ALREADY_RECORDED
        setDiscoveryData((prev) => {
          if (!prev) return prev;
          const updatedAccounts = (prev.accounts || []).map((a) => {
            const bal = liveBalances[String(a.id)];
            return bal
              ? { ...a, deposit_krw: Number(bal.deposit_krw), deposit_usd: Number(bal.deposit_usd) }
              : a;
          });
          return { ...prev, accounts: updatedAccounts };
        });
        setRows((prev) =>
          prev.map((r) =>
            committedRowIds.has(r.id)
              ? { ...r, status: 'ALREADY_RECORDED', status_reason: '방금 승인 반영 완료', selected: false }
              : r
          )
        );
        setBatchRequestIds({});
        setStatusMessage(`${committedCount}건의 거래를 시간순으로 장부에 반영했습니다. (5번 탭 > 기록 조회에서 묶음 취소 가능)`);

        await onChanged?.();
        const otherPerfPortfolios = [...affectedPerformancePortfolios].filter((p) => String(p) !== String(portfolioId));
        if (otherPerfPortfolios.length > 0) {
          await Promise.allSettled(otherPerfPortfolios.map((p) => api.capturePerformance(p)));
        }
      } catch (err) {
        if (committedCount > 0) {
          setRows((prev) =>
            prev.map((r) =>
              committedRowIds.has(r.id)
                ? { ...r, status: 'ALREADY_RECORDED', status_reason: '방금 승인 반영 완료', selected: false }
                : r
            )
          );
          await onChanged?.();
          setErrorMessage(`일부 포트폴리오(${committedCount}건) 반영 후 오류 발생: ${err.message}`);
        } else {
          setErrorMessage(err.message || '장부 반영 중 오류가 발생했습니다. 장부는 변경되지 않았습니다.');
        }
      } finally {
        setCommitting(false);
        setWritingBusy(false, false);
      }
    });
  };

  const hiddenCount = useMemo(
    () => rows.filter((r) => r.status === 'ALREADY_RECORDED' || r.status === 'DISMISSED').length,
    [rows]
  );

  return (
    <section className="section-card namuh-discovery-panel" aria-labelledby="namuh-discovery-heading">
      <div className="namuh-discovery-head">
        <div>
          <h3 id="namuh-discovery-heading">나무 미반영 거래내역 탐색</h3>
          <p className="history-muted">나무 API 체결·이체·환전·배당 내역을 시간순으로 찾아 확인 후 승인 반영합니다.</p>
        </div>
      </div>

      <search>
        <form className="namuh-discovery-bar" onSubmit={runDiscovery}>
          <div className="namuh-discovery-filter-group">
            <label htmlFor="namuh-period-select">탐색 기간</label>
            <select
              id="namuh-period-select"
              name="period"
              className="input-select"
              value={periodPreset}
              disabled={busy || disabled}
              onChange={(e) => setPeriodPreset(e.target.value)}
            >
              {PERIOD_OPTIONS.map((opt) => (
                <option key={opt.id} value={opt.id}>{opt.label}</option>
              ))}
            </select>
          </div>
          <div className="namuh-discovery-filter-group">
            <label htmlFor="namuh-scope-select">탐색 범위</label>
            <select
              id="namuh-scope-select"
              name="scope"
              className="input-select"
              value={scope}
              disabled={busy || disabled}
              onChange={(e) => setScope(e.target.value)}
            >
              <option value="all">전체 포트폴리오 통합</option>
              <option value="current">현재 포트폴리오만</option>
            </select>
          </div>
          <button
            type="submit"
            className="btn btn-primary namuh-discover-submit"
            disabled={busy || disabled}
          >
            <Search size={16} aria-hidden="true" />
            <span>{discovering ? '나무 API 조회 중…' : '미반영 거래내역 탐색'}</span>
          </button>
        </form>
      </search>

      {errorMessage && <p className="namuh-sync-alert is-error" role="alert">{errorMessage}</p>}
      {statusMessage && <p className="namuh-sync-alert is-ok" role="status">{statusMessage}</p>}

      {discoveryData && (
        <div className="namuh-discovery-results">
          {discoveryData.account_errors?.length > 0 && (
            <div className="namuh-sync-warning-box" role="alert">
              {discoveryData.account_errors.map((err) => (
                <p key={err.account_id}>{err.account_alias}: {err.message}</p>
              ))}
            </div>
          )}

          {discoveryData.unsupported_accounts?.length > 0 && (
            <div className="namuh-unsupported-banner">
              <div className="namuh-unsupported-text">
                <strong>API 조회 제외 계좌 ({discoveryData.unsupported_accounts.map((a) => a.account_alias).join(' · ')})</strong>
                <span>
                  절세·연금계좌는 나무 API 정책상 직접 조회가 제한됩니다. 위탁·CMA 계좌에서 이체한 내역은 아래 카드에서 <b>상대 계좌</b>로 선택하면 양쪽 예수금이 동시 반영되며, 외부 은행 입금이나 계좌 내 매매는 알림 붙여넣기를 이용해주세요.
                </span>
              </div>
              {onOpenKakaoPaste && (
                <button type="button" className="btn btn-secondary btn-sm namuh-nowrap-btn" onClick={onOpenKakaoPaste}>
                  <span>NH 알림 붙여넣기 열기</span>
                  <ArrowRight size={14} aria-hidden="true" />
                </button>
              )}
            </div>
          )}

          <div className="namuh-discovery-toolbar">
            <div className="namuh-count-chips">
              <span className="namuh-chip is-primary">미반영 {rows.filter((r) => r.status === 'UNRECORDED' && r.actionable).length}건</span>
              {rows.some((r) => r.status === 'POSSIBLE_DUPLICATE') && (
                <span className="namuh-chip is-warn">유사기록 확인 {rows.filter((r) => r.status === 'POSSIBLE_DUPLICATE').length}건</span>
              )}
              {hiddenCount > 0 && (
                <button
                  type="button"
                  className="namuh-chip-toggle"
                  aria-pressed={showAllStatuses}
                  onClick={() => setShowAllStatuses((v) => !v)}
                >
                  {showAllStatuses ? '반영 완료·무시 항목 숨기기' : `반영 완료·무시 ${hiddenCount}건 보기`}
                </button>
              )}
            </div>
            {actionableVisibleRows.length > 0 && (
              <button
                type="button"
                className="btn btn-secondary btn-sm namuh-nowrap-btn"
                disabled={busy || disabled}
                onClick={toggleSelectAll}
              >
                {actionableVisibleRows.every((r) => r.selected) ? '선택 해제' : `전체 선택 (${actionableVisibleRows.length}건)`}
              </button>
            )}
          </div>

          {visibleRows.length === 0 ? (
            <div className="namuh-empty-state">
              <CheckCircle2 size={20} aria-hidden="true" />
              <span>현재 기간에 확인이 필요한 미반영 거래가 없습니다.</span>
            </div>
          ) : (
            <ol className="namuh-candidate-list" aria-label="시간순 탐색 거래 목록">
              {visibleRows.map((row, index) => {
                const rowErrors = row.actionable && row.status !== 'ALREADY_RECORDED' && row.status !== 'DISMISSED'
                  ? validateCandidateForCommit(row, discoveryData)
                  : [];
                const canSelect = row.actionable && row.status !== 'ALREADY_RECORDED' && row.status !== 'DISMISSED';
                const peerId = peerAccountIdOf(row);
                const unit = row.unit_label || '주';
                const portfolioAssets = (discoveryData.assets || []).filter(
                  (a) => String(a.portfolio_id) === String(row.portfolio_id) && !a.is_deposit
                );

                return (
                  <li
                    key={row.id}
                    className={`namuh-sync-card ${row.selected ? 'is-selected' : ''} status-${row.status.toLowerCase()}`}
                  >
                    <div className="namuh-card-top">
                      <div className="namuh-card-check-wrap">
                        {canSelect ? (
                          <>
                            <input
                              type="checkbox"
                              id={`namuh-chk-${row.id}`}
                              checked={Boolean(row.selected)}
                              disabled={busy || disabled}
                              onChange={(e) => updateRow(row.id, { selected: e.target.checked })}
                            />
                            <label htmlFor={`namuh-chk-${row.id}`} className="namuh-seq-label">
                              #{index + 1} · {row.event_date.slice(5)}
                            </label>
                          </>
                        ) : (
                          <span className="namuh-seq-label">#{index + 1} · {row.event_date.slice(5)}</span>
                        )}
                        <span className={`namuh-kind-badge tone-${kindBadgeTone(row)}`}>{kindBadgeLabel(row)}</span>
                      </div>
                      <span className="namuh-account-pill">
                        {scope === 'all' ? `${row.portfolio_name} · ` : ''}{row.account_alias}
                      </span>
                    </div>

                    <div className="namuh-card-main">
                      {(row.kind === 'BUY' || row.kind === 'SELL') && (
                        <>
                          <div className="namuh-card-title">
                            {row.asset_name} <span className="namuh-ticker-sub">({row.ticker})</span>
                          </div>
                          <div className="namuh-card-amount">
                            {Number(row.quantity).toLocaleString()} {unit} ×{' '}
                            {row.trade_currency === 'USD' ? formatUSD(row.price) : formatKRW(row.price)}
                            <span className="namuh-amount-total">
                              {' '}({row.trade_currency === 'USD' ? formatUSD(row.quantity * row.price) : formatKRW(row.krwAmount)})
                            </span>
                          </div>
                          {Number(row.fee_amount) > 0 && (
                            <div className="namuh-card-sub">
                              실제 수수료·세금 {row.trade_currency === 'USD' ? formatUSD(row.fee_amount) : formatKRW(row.fee_amount)}
                              {row.trade_currency !== 'USD' && row.fee_detail?.commission > 0 && row.fee_detail?.vat > 0
                                ? ` (수수료 ${formatKRW(row.fee_detail.commission)} + 부가세 ${formatKRW(row.fee_detail.vat)})`
                                : ''}
                            </div>
                          )}
                          {row.broker_order_no && (
                            <div className="namuh-card-sub">주문번호 #{row.broker_order_no}</div>
                          )}
                        </>
                      )}

                      {(row.kind === 'DEPOSIT' || row.kind === 'WITHDRAW') && (
                        <>
                          <div className="namuh-card-amount">{formatKRW(row.krwAmount)}</div>
                          <div className="namuh-card-sub">
                            적요: {row.summary_label}
                            {row.paired && row.destination_account_alias ? ` · 자동 페어링 완료` : ''}
                          </div>
                        </>
                      )}

                      {(row.kind === 'EXCHANGE_IN' || row.kind === 'EXCHANGE_OUT') && (
                        <>
                          <div className="namuh-card-amount">
                            {row.kind === 'EXCHANGE_IN'
                              ? `${formatKRW(row.krwAmount)} → ${row.usdAmount > 0 ? formatUSD(row.usdAmount) : 'USD 입력 필요'}`
                              : `${row.usdAmount > 0 ? formatUSD(row.usdAmount) : 'USD 입력 필요'} → ${formatKRW(row.krwAmount)}`}
                          </div>
                          {row.usdAmount > 0 && row.krwAmount > 0 && (
                            <div className="namuh-card-sub">
                              적용환율 약 {(row.krwAmount / row.usdAmount).toFixed(2)}원/USD
                            </div>
                          )}
                        </>
                      )}

                      {row.kind === 'DIVIDEND' && (
                        <>
                          <div className="namuh-card-title">{row.asset_name || row.ticker || '배당·분배금'}</div>
                          <div className="namuh-card-amount">
                            실수령 {row.dividend_currency === 'USD' ? formatUSD(row.usdAmount) : formatKRW(row.krwAmount)}
                          </div>
                          <div className="namuh-card-sub">
                            세전 {row.dividend_currency === 'USD' ? formatUSD(row.gross_amount || 0) : formatKRW(row.gross_amount || 0)}
                            {' · '}세금 {row.dividend_currency === 'USD' ? formatUSD(row.tax_amount || 0) : formatKRW(row.tax_amount || 0)}
                          </div>
                        </>
                      )}

                      {!row.actionable && (
                        <div className="namuh-card-amount">
                          {row.summary_label} · {row.trade_currency === 'USD' ? formatUSD(row.usdAmount) : formatKRW(row.krwAmount)}
                        </div>
                      )}
                    </div>

                    {/* Inline Controls for Cash / Transfer Counterparty */}
                    {canSelect && (row.kind === 'DEPOSIT' || row.kind === 'WITHDRAW') && (
                      <div className="namuh-inline-controls">
                        <div className="namuh-mode-pills" role="group" aria-label="입출금 유형 선택">
                          <button
                            type="button"
                            className={`namuh-pill-btn ${row.external ? 'is-active' : ''}`}
                            disabled={busy || disabled}
                            onClick={() => updateRow(row.id, { external: true, crossPortfolio: false, sourceAccountId: '', destinationAccountId: '' })}
                          >
                            {row.kind === 'DEPOSIT' ? '외부 은행 입금' : '외부 출금'}
                          </button>
                          <button
                            type="button"
                            className={`namuh-pill-btn ${!row.external ? 'is-active' : ''}`}
                            disabled={busy || disabled}
                            onClick={() => updateRow(row.id, { external: false, existingFlowId: '' })}
                          >
                            앱 내 계좌 이체
                          </button>
                        </div>

                        {!row.external && (
                          <div className="namuh-peer-picker">
                            <label htmlFor={`peer-sel-${row.id}`}>
                              {row.kind === 'WITHDRAW' ? '입금받는 상대 계좌' : '출금한 상대 계좌'}
                            </label>
                            {quickTransferTargets.length > 0 && (
                              <div className="namuh-quick-peers">
                                {quickTransferTargets
                                  .filter((a) => String(a.id) !== String(row.account_id))
                                  .map((acc) => (
                                    <button
                                      key={acc.id}
                                      type="button"
                                      className={`namuh-quick-peer-btn ${String(peerId) === String(acc.id) ? 'is-selected' : ''}`}
                                      disabled={busy || disabled}
                                      onClick={() =>
                                        updateRow(row.id, (curr) => ({
                                          ...applyCounterpartyAccount(curr, acc.id, allTransferAccounts),
                                          selected: true,
                                        }))
                                      }
                                    >
                                      {acc.account_alias}
                                    </button>
                                  ))}
                              </div>
                            )}
                            <select
                              id={`peer-sel-${row.id}`}
                              className="input-select"
                              value={peerId}
                              disabled={busy || disabled}
                              onChange={(e) =>
                                updateRow(row.id, (curr) => ({
                                  ...applyCounterpartyAccount(curr, e.target.value, allTransferAccounts),
                                  selected: Boolean(e.target.value) || curr.selected,
                                }))
                              }
                            >
                              <option value="">상대 계좌 선택…</option>
                              {allTransferAccounts
                                .filter((a) => String(a.id) !== String(row.account_id))
                                .map((a) => (
                                  <option key={a.id} value={a.id}>
                                    [{a.portfolio_name}] {a.account_alias} ({a.account_type})
                                  </option>
                                ))}
                            </select>
                          </div>
                        )}
                      </div>
                    )}

                    {/* Inline Controls for FX USD Amount */}
                    {canSelect && (row.kind === 'EXCHANGE_IN' || row.kind === 'EXCHANGE_OUT') && (
                      <div className="namuh-inline-controls">
                        <label htmlFor={`fx-usd-${row.id}`}>환전 외화 금액 (USD)</label>
                        <input
                          id={`fx-usd-${row.id}`}
                          type="number"
                          inputMode="decimal"
                          min="0.01"
                          step="0.01"
                          className="input-number"
                          placeholder="예: 1432.31"
                          value={row.usdAmount > 0 ? row.usdAmount : ''}
                          disabled={busy || disabled}
                          onChange={(e) => {
                            const val = Number(e.target.value || 0);
                            updateRow(row.id, {
                              usdAmount: val,
                              quotedRate: val > 0 ? Number((row.krwAmount / val).toFixed(2)) : 0,
                              selected: val > 0 ? true : row.selected,
                            });
                          }}
                        />
                      </div>
                    )}

                    {/* Inline Controls for US SELL FX Rate */}
                    {canSelect && row.kind === 'SELL' && row.trade_currency === 'USD' && (
                      <div className="namuh-inline-controls">
                        <label htmlFor={`sell-fx-${row.id}`}>매도 수취기준환율 (원/USD)</label>
                        <input
                          id={`sell-fx-${row.id}`}
                          type="number"
                          inputMode="decimal"
                          min="1"
                          step="0.01"
                          className="input-number"
                          value={row.exchangeRate}
                          disabled={busy || disabled}
                          onChange={(e) => updateRow(row.id, { exchangeRate: e.target.value })}
                        />
                      </div>
                    )}

                    {/* Inline Controls for Dividend */}
                    {canSelect && row.kind === 'DIVIDEND' && (
                      <div className="namuh-inline-controls">
                        {!row.asset_id && (
                          <>
                            <label htmlFor={`div-ast-${row.id}`}>배당 종목</label>
                            <select
                              id={`div-ast-${row.id}`}
                              className="input-select"
                              value={row.asset_id}
                              disabled={busy || disabled}
                              onChange={(e) => updateRow(row.id, { asset_id: e.target.value })}
                            >
                              <option value="">종목 선택…</option>
                              {portfolioAssets
                                .filter((a) => a.market === (row.dividend_currency === 'USD' ? 'US' : 'KR') && a.ticker !== 'M04020000')
                                .map((a) => (
                                  <option key={a.id} value={a.id}>{a.name} ({a.ticker})</option>
                                ))}
                            </select>
                          </>
                        )}
                        {row.dividend_currency === 'USD' ? (
                          <div className="namuh-inline-two-col">
                            <div>
                              <label htmlFor={`div-ex-${row.id}`}>배당락일</label>
                              <input
                                id={`div-ex-${row.id}`}
                                type="date"
                                max={row.event_date}
                                className="input-text"
                                value={row.dividendExDate}
                                disabled={busy || disabled}
                                onChange={(e) => updateRow(row.id, { dividendExDate: e.target.value, selected: Boolean(e.target.value) })}
                              />
                            </div>
                            <div>
                              <label htmlFor={`div-rt-${row.id}`}>입금일 환율</label>
                              <input
                                id={`div-rt-${row.id}`}
                                type="number"
                                inputMode="decimal"
                                step="0.01"
                                className="input-number"
                                value={row.receiptRate}
                                disabled={busy || disabled}
                                onChange={(e) => updateRow(row.id, { receiptRate: e.target.value })}
                              />
                            </div>
                          </div>
                        ) : (
                          <div>
                            <label htmlFor={`div-ref-${row.id}`}>배당 기준일</label>
                            <input
                              id={`div-ref-${row.id}`}
                              type="date"
                              max={row.event_date}
                              className="input-text"
                              value={row.referenceDate}
                              disabled={busy || disabled}
                              onChange={(e) => updateRow(row.id, { referenceDate: e.target.value })}
                            />
                          </div>
                        )}
                      </div>
                    )}

                    {/* Possible Duplicate Confirmation / Flow Linking */}
                    {canSelect && row.status === 'POSSIBLE_DUPLICATE' && (
                      <div className="namuh-dup-box">
                        <p>{row.status_reason}</p>
                        {row.matching_flows?.length > 0 && row.external && (
                          <div>
                            <label htmlFor={`flow-lnk-${row.id}`}>기존 성과 입출금 기록 연결</label>
                            <select
                              id={`flow-lnk-${row.id}`}
                              className="input-select"
                              value={row.existingFlowId}
                              disabled={busy || disabled}
                              onChange={(e) => updateRow(row.id, { existingFlowId: e.target.value, selected: Boolean(e.target.value) || row.duplicateConfirmed })}
                            >
                              <option value="">새 성과 입출금으로 별도 생성</option>
                              {row.matching_flows.map((f) => (
                                <option key={f.id} value={f.id}>
                                  기존 {formatKRW(Math.abs(f.amount_krw))} 기록에 예수금만 연결 {f.notes ? `(${f.notes})` : ''}
                                </option>
                              ))}
                            </select>
                          </div>
                        )}
                        {!row.existingFlowId && (
                          <div className="namuh-dup-check">
                            <input
                              type="checkbox"
                              id={`dup-ok-${row.id}`}
                              checked={Boolean(row.duplicateConfirmed)}
                              disabled={busy || disabled}
                              onChange={(e) => updateRow(row.id, { duplicateConfirmed: e.target.checked, selected: e.target.checked })}
                            />
                            <label htmlFor={`dup-ok-${row.id}`}>기존 기록과 별개의 실제 거래임을 확인했습니다.</label>
                          </div>
                        )}
                      </div>
                    )}

                    {(row.warnings || []).map((w) => (
                      <p key={w} className="namuh-card-note">{w}</p>
                    ))}
                    {row.selected && rowErrors.map((err) => (
                      <p key={err} className="namuh-card-error" role="alert">{err}</p>
                    ))}

                    <div className="namuh-card-actions">
                      {row.status === 'ALREADY_RECORDED' && (
                        <span className="namuh-status-tag is-done">{row.status_reason || '장부 반영 완료'}</span>
                      )}
                      {row.status === 'DISMISSED' && (
                        <button
                          type="button"
                          className="btn btn-secondary btn-sm namuh-nowrap-btn"
                          disabled={busy || disabled}
                          onClick={() => handleRestore(row)}
                        >
                          <RotateCcw size={14} aria-hidden="true" />
                          <span>무시 해제</span>
                        </button>
                      )}
                      {canSelect && (
                        <>
                          <button
                            type="button"
                            className="btn btn-secondary btn-sm namuh-nowrap-btn"
                            disabled={busy || disabled || rowErrors.length > 0}
                            onClick={() => commitRows([row])}
                          >
                            이 건만 승인
                          </button>
                          <button
                            type="button"
                            className="btn btn-secondary btn-sm namuh-nowrap-btn"
                            disabled={busy || disabled}
                            onClick={() => handleDismiss(row)}
                          >
                            <EyeOff size={14} aria-hidden="true" />
                            <span>무시</span>
                          </button>
                        </>
                      )}
                    </div>
                  </li>
                );
              })}
            </ol>
          )}

          {selectedRows.length > 0 && (
            <div className="namuh-approval-footer">
              <details className="namuh-balance-disclosure">
                <summary className="namuh-balance-summary">
                  <span>선택 {selectedRows.length}건 반영 후 예상 예수금 ({preview.touchedAccounts.length}개 계좌)</span>
                  <span className="namuh-balance-toggle-hint">펼쳐서 확인</span>
                </summary>
                <div className="namuh-balance-preview-list">
                  {preview.touchedAccounts.map((acc) => (
                    <div key={acc.account_id} className="namuh-balance-preview-item">
                      <span className="namuh-preview-acct">{acc.account_alias}</span>
                      <span className="namuh-preview-vals">
                        원화 {formatKRW(acc.before_krw)} → <strong>{formatKRW(acc.after_krw)}</strong>
                        {Math.abs(acc.before_usd) > 0 || Math.abs(acc.after_usd) > 0
                          ? ` · 달러 ${formatUSD(acc.before_usd)} → ${formatUSD(acc.after_usd)}`
                          : ''}
                      </span>
                    </div>
                  ))}
                </div>
              </details>
              {preview.errors.map((err) => (
                <p key={err} className="namuh-card-error" role="alert">{err}</p>
              ))}
              <button
                type="button"
                className="btn btn-primary btn-block namuh-bulk-approve-btn"
                disabled={busy || disabled || preview.errors.length > 0}
                onClick={() => commitRows(selectedRows)}
              >
                {committing
                  ? '장부에 원자적으로 반영 중…'
                  : `선택 ${selectedRows.length}건 시간순 일괄 승인 반영`}
              </button>
            </div>
          )}
        </div>
      )}
    </section>
  );
}
