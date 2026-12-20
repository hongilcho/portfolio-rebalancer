/** Pure helpers for read-only NH periodic balance check banners and settlement handoff. */

const STATUS_LABELS = {
  MATCHED: '일치',
  MICRO_FEE_DRIFT: '소액 수수료·반올림 추정',
  UNRECORDED_CREDIT: '소액 입금·배당 추정',
  MATERIAL_MISMATCH: '수량·고액 불일치',
  ERROR: '조회 실패',
};

export function statusLabel(status) {
  return STATUS_LABELS[status] || status || '확인 필요';
}

export function statusTone(status) {
  if (status === 'MATCHED') return 'matched';
  if (status === 'MICRO_FEE_DRIFT') return 'micro';
  if (status === 'UNRECORDED_CREDIT') return 'credit';
  if (status === 'MATERIAL_MISMATCH') return 'material';
  return 'error';
}

export function buildSettlementRequest(item, suggestion) {
  if (!item || !suggestion) return null;
  if (!['MICRO_FEE_DRIFT', 'UNRECORDED_CREDIT'].includes(item.status)) return null;
  if (item.account_type === 'CMA' || item.summary?.recommended_action === 'REVIEW_CMA') return null;
  if (!['KRW', 'USD'].includes(suggestion.currency)) return null;
  if (!['COST_SETTLEMENT', 'BALANCE_SETTLEMENT'].includes(suggestion.classification)) return null;
  const target = Number(suggestion.target_balance);
  if (!Number.isFinite(target) || target < 0) return null;
  return {
    source: 'namuh_check',
    portfolioId: item.portfolio_id,
    accountId: String(item.account_id),
    currency: suggestion.currency,
    balance: target,
    classification: suggestion.classification,
    reason: suggestion.default_reason || '나무 잔고 대조 정산',
    checkedAt: item.checked_at,
    slot: item.slot,
  };
}

export function formatCheckTime(iso) {
  if (!iso) return '기록 없음';
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return String(iso);
  try {
    const parts = new Intl.DateTimeFormat('ko-KR', {
      timeZone: 'Asia/Seoul',
      month: '2-digit',
      day: '2-digit',
      hour: '2-digit',
      minute: '2-digit',
      hour12: false,
    }).formatToParts(date);
    const get = (type) => parts.find((p) => p.type === type)?.value || '';
    return `${get('month')}/${get('day')} ${get('hour')}:${get('minute')}`;
  } catch {
    return date.toISOString().slice(5, 16).replace('T', ' ');
  }
}

export function latestCheckedAt(data) {
  if (!data) return null;
  const times = (data.items || [])
    .map((item) => item.checked_at)
    .filter(Boolean)
    .sort();
  return times[times.length - 1] || data.last_run?.finished_at || data.last_run?.started_at || null;
}
