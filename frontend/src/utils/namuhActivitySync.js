import { estimateFee } from './tradingFees.js';

export function kindBadgeLabel(row) {
  if (row.kind === 'DEPOSIT') return row.external ? '원화 입금' : '계좌 이체';
  if (row.kind === 'WITHDRAW') return row.external ? '원화 출금' : '계좌 이체';
  if (row.kind === 'EXCHANGE_IN') return '외화매수 환전';
  if (row.kind === 'EXCHANGE_OUT') return '외화매도 환전';
  if (row.kind === 'SELL') return '매도 체결';
  if (row.kind === 'BUY') return '매수 체결';
  if (row.kind === 'DIVIDEND') return row.dividend_currency === 'USD' ? '해외 배당' : '국내 배당';
  if (row.kind === 'INFO_INTEREST') return '이자·이용료';
  if (row.kind === 'INFO_USD_TRANSFER') return '외화이체 안내';
  return row.kind;
}

export function kindBadgeTone(row) {
  if (row.kind === 'DEPOSIT' || row.kind === 'DIVIDEND') return 'inflow';
  if (row.kind === 'WITHDRAW' && !row.external) return 'transfer';
  if (row.kind === 'EXCHANGE_IN' || row.kind === 'EXCHANGE_OUT') return 'fx';
  if (row.kind === 'SELL') return 'sell';
  if (row.kind === 'BUY') return 'buy';
  if (row.kind === 'WITHDRAW') return 'outflow';
  return 'info';
}

export function hydrateCandidate(cand) {
  return {
    ...cand,
    selected: Boolean(cand.default_selected),
    external: Boolean(cand.external),
    crossPortfolio: Boolean(cand.cross_portfolio),
    sourceAccountId: cand.source_account_id ? String(cand.source_account_id) : '',
    destinationAccountId: cand.destination_account_id ? String(cand.destination_account_id) : '',
    existingFlowId: cand.existing_flow_id ? String(cand.existing_flow_id) : '',
    applyCash: cand.apply_cash !== false,
    krwAmount: Number(cand.krw_amount || 0),
    usdAmount: Number(cand.usd_amount || 0),
    quotedRate: Number(cand.quoted_rate || 0),
    exchangeRate: cand.exchange_rate != null ? Number(cand.exchange_rate) : '',
    dividendExDate: cand.dividend_ex_date || '',
    referenceDate: cand.reference_date || '',
    receiptRate: cand.receipt_rate != null ? Number(cand.receipt_rate) : '',
    taxCashApplied: false,
    taxAlreadyReflected: false,
    duplicateConfirmed: false,
  };
}

export function peerAccountIdOf(row) {
  return row.kind === 'DEPOSIT' ? row.sourceAccountId : row.destinationAccountId;
}

export function applyCounterpartyAccount(row, peerAccountId, allAccounts) {
  if (!peerAccountId) {
    return {
      ...row,
      external: false,
      crossPortfolio: false,
      sourceAccountId: '',
      destinationAccountId: '',
    };
  }
  const peer = (allAccounts || []).find((a) => String(a.id) === String(peerAccountId));
  const isCross = Boolean(peer && String(peer.portfolio_id) !== String(row.portfolio_id));
  return {
    ...row,
    external: false,
    crossPortfolio: isCross,
    sourceAccountId: row.kind === 'DEPOSIT' ? String(peerAccountId) : '',
    destinationAccountId: row.kind === 'WITHDRAW' ? String(peerAccountId) : '',
    existingFlowId: '',
  };
}

export function validateCandidateForCommit(row, discoveryData) {
  const errors = [];
  if (!row.actionable) {
    errors.push('참고용 안내 항목은 자동 장부 반영 대상이 아닙니다.');
    return errors;
  }
  if (row.status === 'ALREADY_RECORDED') {
    errors.push('이미 장부에 반영된 거래입니다.');
    return errors;
  }
  if (row.status === 'POSSIBLE_DUPLICATE' && !row.duplicateConfirmed && !row.existingFlowId) {
    errors.push('동일·유사 기록이 있습니다. 기존 기록과 별도 거래임을 체크하거나 성과 기록을 연결해주세요.');
  }

  if (row.kind === 'BUY' || row.kind === 'SELL') {
    if (!row.asset_id || row.asset_issue === 'UNMAPPED_ASSET') {
      errors.push('앱에 등록되지 않은 종목입니다. 6번 설정 탭에서 종목을 먼저 등록해주세요.');
    } else if (row.asset_issue === 'DISALLOWED_ACCOUNT') {
      errors.push('해당 계좌에 허용되지 않은 종목입니다. 6번 설정 탭에서 허용 계좌를 추가해주세요.');
    }
    if (!(Number(row.quantity) > 0 && Number(row.price) > 0)) {
      errors.push('체결 수량과 단가를 확인해주세요.');
    }
    if (row.trade_currency === 'USD' && row.kind === 'SELL') {
      const fx = Number(row.exchangeRate || discoveryData?.exchange_rate || 0);
      if (!(fx > 0)) errors.push('해외 매도 수취기준환율을 입력해주세요.');
    }
  } else if (row.kind === 'EXCHANGE_IN' || row.kind === 'EXCHANGE_OUT') {
    if (!(Number(row.krwAmount) > 0)) errors.push('환전 원화 금액을 확인해주세요.');
    if (!(Number(row.usdAmount) > 0)) errors.push('환전된 외화(USD) 금액을 입력해주세요.');
  } else if (row.kind === 'DEPOSIT' || row.kind === 'WITHDRAW') {
    if (!row.external) {
      const peerId = peerAccountIdOf(row);
      if (!peerId || String(peerId) === String(row.account_id)) {
        errors.push('이체 상대 계좌를 선택해주세요.');
      }
    }
  } else if (row.kind === 'DIVIDEND') {
    if (!row.asset_id) errors.push('배당 지급 종목을 선택해주세요.');
    if (row.dividend_currency === 'USD') {
      if (!row.dividendExDate || row.dividendExDate > row.event_date) {
        errors.push('중복 방지를 위해 확인한 해외 배당락일을 지정해주세요.');
      }
      if (!(Number(row.receiptRate || discoveryData?.exchange_rate) > 0)) {
        errors.push('입금일 평가환율을 확인해주세요.');
      }
    } else if (!row.referenceDate || row.referenceDate > row.event_date) {
      errors.push('배당 기준일을 확인해주세요.');
    }
  }
  return errors;
}

export function toNoticeApiRow(row, discoveryData) {
  const fxFallback = Number(discoveryData?.exchange_rate || 1380);
  const isForeignDiv = row.kind === 'DIVIDEND' && row.dividend_currency === 'USD';
  const isDiv = row.kind === 'DIVIDEND';
  const isTrade = row.kind === 'BUY' || row.kind === 'SELL';
  const quotedRate =
    Number(row.quotedRate) > 0
      ? Number(row.quotedRate)
      : Number(row.usdAmount) > 0 && Number(row.krwAmount) > 0
        ? Number((Number(row.krwAmount) / Number(row.usdAmount)).toFixed(2))
        : 0;

  return {
    kind: row.kind,
    account_id: String(row.account_id),
    event_date: row.event_date,
    occurred_at: null,
    source_account_id: !row.external && row.kind === 'DEPOSIT' ? (row.sourceAccountId || null) : null,
    destination_account_id: !row.external && row.kind === 'WITHDRAW' ? (row.destinationAccountId || null) : null,
    cross_portfolio: !row.external ? Boolean(row.crossPortfolio) : false,
    counterparty_flow_id: null,
    external: isDiv ? false : Boolean(row.external),
    apply_cash: Boolean(row.applyCash),
    existing_flow_id: (row.kind === 'DEPOSIT' || row.kind === 'WITHDRAW') && row.existingFlowId ? row.existingFlowId : null,
    duplicate_confirmed: Boolean(row.duplicateConfirmed),
    fingerprint: row.fingerprint || '',
    asset_id: row.asset_id ? String(row.asset_id) : '',
    quantity: isTrade ? Number(row.quantity || 0) : 0,
    price: isTrade ? Number(row.price || 0) : 0,
    trade_currency: row.trade_currency === 'USD' ? 'USD' : 'KRW',
    broker_order_no: isTrade ? String(row.broker_order_no || '') : '',
    import_source: isTrade ? 'NAMUH_API' : null,
    exchange_rate:
      isTrade && row.trade_currency === 'USD' && row.kind === 'SELL'
        ? Number(row.exchangeRate || fxFallback)
        : null,
    fee_amount:
      isTrade && row.fee_amount != null
        ? Number(row.fee_amount)
        : isForeignDiv
          ? Number(row.fee_amount || 0)
          : null,
    krw_amount: Number(row.krwAmount || 0),
    usd_amount: Number(row.usdAmount || 0),
    quoted_rate: quotedRate,
    reported_available_krw: Number.isFinite(row.reported_available_krw) ? row.reported_available_krw : null,
    notes: row.summary_label ? `나무 API 탐색 승인 (${row.summary_label})` : '나무 API 탐색 승인',
    ...(isDiv
      ? {
          reference_date: isForeignDiv ? row.dividendExDate : (row.referenceDate || row.event_date),
          dividend_ex_date: row.dividendExDate || null,
          gross_amount: row.gross_amount != null ? Number(row.gross_amount) : null,
          tax_amount: row.tax_amount != null ? Number(row.tax_amount) : null,
        }
      : {}),
    ...(isForeignDiv
      ? {
          dividend_currency: 'USD',
          krw_tax: Number(row.krw_tax || 0),
          tax_cash_applied: Boolean(row.taxCashApplied),
          tax_already_reflected: Boolean(row.taxAlreadyReflected),
          receipt_rate: Number(row.receiptRate || fxFallback),
        }
      : {}),
  };
}

function applyRowToBalances(row, balances, usdCosts, accountsById, assetsById, fxFallback, errors) {
  const aid = String(row.account_id);
  const cash = balances[aid];
  if (!cash) return;

  if (row.kind === 'DEPOSIT' || row.kind === 'WITHDRAW') {
    if (row.applyCash) {
      const sign = row.kind === 'WITHDRAW' ? -1 : 1;
      const amt = Number(row.krwAmount || 0);
      cash.deposit_krw += sign * amt;
      if (!row.external) {
        const peerId = String(peerAccountIdOf(row) || '');
        if (balances[peerId]) balances[peerId].deposit_krw -= sign * amt;
        if (balances[peerId] && balances[peerId].deposit_krw < -1e-6) {
          errors.push(`${accountsById[peerId]?.account_alias || '상대 계좌'}의 원화 예수금이 부족합니다.`);
        }
      }
      if (cash.deposit_krw < -1e-6) {
        errors.push(`${accountsById[aid]?.account_alias || '출금 계좌'}의 원화 예수금이 부족합니다. 입금·매도 순서를 확인해주세요.`);
      }
    }
    return;
  }

  if (row.kind === 'EXCHANGE_IN') {
    const krw = Number(row.krwAmount || 0);
    const usd = Number(row.usdAmount || 0);
    if (!usdCosts[aid] && Math.abs(cash.deposit_usd) < 1e-6) {
      usdCosts[aid] = { balance: 0, cost: 0, lastDate: row.event_date };
    }
    if (!usdCosts[aid]) {
      errors.push(`${accountsById[aid]?.account_alias}: 기존 달러 잔고의 시작 기준환율을 먼저 등록해주세요.`);
    } else if (row.event_date < usdCosts[aid].lastDate) {
      errors.push(`${accountsById[aid]?.account_alias}: 기존 달러 원가 기록(${usdCosts[aid].lastDate})보다 이전 날짜의 환전입니다.`);
    } else {
      usdCosts[aid].balance += usd;
      usdCosts[aid].cost += krw;
      usdCosts[aid].lastDate = row.event_date;
    }
    cash.deposit_krw -= krw;
    cash.deposit_usd += usd;
    if (cash.deposit_krw < -1e-6) {
      errors.push(`${accountsById[aid]?.account_alias}: 환전에 필요한 원화 예수금이 부족합니다.`);
    }
    return;
  }

  if (row.kind === 'EXCHANGE_OUT') {
    const krw = Number(row.krwAmount || 0);
    const usd = Number(row.usdAmount || 0);
    if (!usdCosts[aid]) {
      errors.push(`${accountsById[aid]?.account_alias}: 달러 시작 기준환율을 먼저 등록해주세요.`);
    } else if (row.event_date < usdCosts[aid].lastDate) {
      errors.push(`${accountsById[aid]?.account_alias}: 기존 달러 원가 기록(${usdCosts[aid].lastDate})보다 이전 날짜의 외화매도입니다.`);
    } else if (cash.deposit_usd + 1e-6 < usd) {
      errors.push(`${accountsById[aid]?.account_alias}: 외화매도에 필요한 달러 잔고가 부족합니다.`);
    } else {
      const nextUsd = Math.max(0, usdCosts[aid].balance - usd);
      usdCosts[aid].cost = usdCosts[aid].balance > 0 ? usdCosts[aid].cost * (nextUsd / usdCosts[aid].balance) : 0;
      usdCosts[aid].balance = nextUsd;
      usdCosts[aid].lastDate = row.event_date;
    }
    cash.deposit_usd -= usd;
    cash.deposit_krw += krw;
    return;
  }

  if (row.kind === 'DIVIDEND') {
    if (row.dividend_currency === 'USD') {
      if (row.applyCash) {
        const usd = Number(row.usdAmount || 0);
        const rate = Number(row.receiptRate || fxFallback);
        if (!usdCosts[aid] && Math.abs(cash.deposit_usd) < 1e-6) {
          usdCosts[aid] = { balance: 0, cost: 0, lastDate: row.event_date };
        }
        if (!usdCosts[aid]) {
          errors.push(`${accountsById[aid]?.account_alias}: 기존 달러 잔고의 시작 기준환율을 먼저 등록해주세요.`);
        } else if (row.event_date < usdCosts[aid].lastDate) {
          errors.push(`${accountsById[aid]?.account_alias}: 기존 달러 기록보다 이전 날짜의 배당입니다.`);
        } else {
          usdCosts[aid].balance += usd;
          usdCosts[aid].cost += usd * rate;
          usdCosts[aid].lastDate = row.event_date;
        }
        cash.deposit_usd += usd;
      }
      if (row.taxCashApplied) {
        cash.deposit_krw -= Number(row.krw_tax || 0);
      }
    } else if (row.applyCash) {
      cash.deposit_krw += Number(row.krwAmount || 0);
    }
    return;
  }

  if (row.kind === 'BUY' || row.kind === 'SELL') {
    const isUsd = row.trade_currency === 'USD';
    const gross = Number(row.quantity || 0) * Number(row.price || 0);
    const acc = accountsById[aid];
    const asset = assetsById[String(row.asset_id)] || { market: isUsd ? 'US' : 'KR', ticker: row.ticker };
    const explicitFee = row.fee_amount != null ? { amount: Number(row.fee_amount), currency: isUsd ? 'USD' : 'KRW' } : null;
    const fee = explicitFee || estimateFee(acc, asset, row.event_date, Number(row.quantity || 0), Number(row.price || 0));

    if (isUsd) {
      const state = usdCosts[aid];
      if (!state) {
        errors.push(`${acc?.account_alias}: 미국 종목 반영 전 달러 시작 기준환율을 등록해주세요.`);
      } else if (row.event_date < state.lastDate) {
        errors.push(`${acc?.account_alias}: 기존 달러 기록(${state.lastDate})보다 이전 날짜의 미국 체결입니다.`);
      }
      if (row.kind === 'BUY' && cash.deposit_usd + 1e-6 < gross) {
        errors.push(`${acc?.account_alias}: 매수에 필요한 달러 예수금이 부족합니다.`);
      }
      cash.deposit_usd += (row.kind === 'SELL' ? 1 : -1) * gross;
      if (fee && cash.deposit_usd + 1e-6 >= fee.amount) {
        cash.deposit_usd -= fee.amount;
      }
      if (state) {
        if (row.kind === 'BUY' && state.balance > 0 && cash.deposit_usd >= -1e-6) {
          const nextUsd = Math.max(0, cash.deposit_usd);
          state.cost *= nextUsd / state.balance;
          state.balance = nextUsd;
        } else if (row.kind === 'SELL') {
          const rate = Number(row.exchangeRate || fxFallback);
          state.balance += gross;
          state.cost += gross * rate;
        }
        state.lastDate = row.event_date;
      }
    } else {
      const requiredKrw = gross + (explicitFee ? explicitFee.amount : 0);
      if (row.kind === 'BUY' && cash.deposit_krw + 1e-6 < requiredKrw) {
        errors.push(`${acc?.account_alias}: 매수에 필요한 원화 예수금이 부족합니다. 입금·이체·매도 항목을 함께 선택했는지 확인해주세요.`);
      }
      cash.deposit_krw += (row.kind === 'SELL' ? 1 : -1) * gross;
      if (fee && cash.deposit_krw + 1e-6 >= fee.amount) {
        cash.deposit_krw -= fee.amount;
      }
    }
  }
}

export function previewSelectedCandidates(selectedRows, discoveryData) {
  if (!discoveryData || !selectedRows.length) {
    return { touchedAccounts: [], errors: [], batches: [] };
  }
  const accountsById = Object.fromEntries((discoveryData.accounts || []).map((a) => [String(a.id), a]));
  const assetsById = Object.fromEntries((discoveryData.assets || []).map((a) => [String(a.id), a]));
  const fxFallback = Number(discoveryData.exchange_rate || 1380);

  const initialCash = {};
  const runningCash = {};
  const usdCosts = {};

  for (const acc of discoveryData.accounts || []) {
    const aid = String(acc.id);
    initialCash[aid] = {
      deposit_krw: Number(acc.deposit_krw || 0),
      deposit_usd: Number(acc.deposit_usd || 0),
    };
    runningCash[aid] = { ...initialCash[aid] };
    const st = (discoveryData.usd_states || {})[aid];
    if (st) {
      usdCosts[aid] = {
        balance: Number(st.usd_balance || 0),
        cost: Number(st.cost_krw || 0),
        lastDate: String(st.last_event_date || ''),
      };
    }
  }

  const errors = [];
  const touchedIds = new Set();

  // Group into portfolio batches preserving first-seen portfolio order (cash-first chronological)
  const portfolioOrder = [];
  const rowsByPortfolio = {};
  for (const row of selectedRows) {
    const rowErrors = validateCandidateForCommit(row, discoveryData);
    rowErrors.forEach((e) => errors.push(`${row.account_alias} (${row.summary_label}): ${e}`));
    const pid = String(row.portfolio_id);
    if (!rowsByPortfolio[pid]) {
      rowsByPortfolio[pid] = [];
      portfolioOrder.push(pid);
    }
    rowsByPortfolio[pid].push(row);
  }

  const batches = [];
  for (const pid of portfolioOrder) {
    const pRows = rowsByPortfolio[pid];
    const batchAccountIds = new Set();
    for (const r of pRows) {
      batchAccountIds.add(String(r.account_id));
      touchedIds.add(String(r.account_id));
      if (!r.external && peerAccountIdOf(r)) {
        batchAccountIds.add(String(peerAccountIdOf(r)));
        touchedIds.add(String(peerAccountIdOf(r)));
      }
    }
    const expectedCash = {};
    for (const aid of batchAccountIds) {
      if (runningCash[aid]) {
        expectedCash[aid] = {
          deposit_krw: Number(runningCash[aid].deposit_krw),
          deposit_usd: Number(runningCash[aid].deposit_usd),
        };
      }
    }
    for (const r of pRows) {
      applyRowToBalances(r, runningCash, usdCosts, accountsById, assetsById, fxFallback, errors);
    }
    batches.push({
      portfolioId: pid,
      expectedCash,
      apiRows: pRows.map((r) => toNoticeApiRow(r, discoveryData)),
      sourceRows: pRows,
    });
  }

  const touchedAccounts = [...touchedIds]
    .filter((aid) => accountsById[aid])
    .map((aid) => ({
      account_id: aid,
      account_alias: accountsById[aid].account_alias,
      portfolio_name: accountsById[aid].portfolio_name,
      before_krw: initialCash[aid].deposit_krw,
      after_krw: runningCash[aid].deposit_krw,
      delta_krw: runningCash[aid].deposit_krw - initialCash[aid].deposit_krw,
      before_usd: initialCash[aid].deposit_usd,
      after_usd: runningCash[aid].deposit_usd,
      delta_usd: runningCash[aid].deposit_usd - initialCash[aid].deposit_usd,
    }));

  return {
    touchedAccounts,
    errors: [...new Set(errors)],
    batches,
  };
}
