import React from 'react';
import WeightDriftOverview from '../Tab1Dashboard/WeightDriftOverview';
import {formatKRW} from '../../utils/formatters';
import { resolvePriorityBuyTarget } from '../../utils/calmMetrics';

export default function AllocationOverview({
  data,
  title = '자산군별 목표 대비 비중',
  calmMode = false,
  onOpenRebalance = null,
}) {
  if(!data)return null;

  if (!calmMode) {
    return <div className="allocation-overview">
      <p><strong>{title}</strong> · 배분 기준 {formatKRW(data.total_value)}</p>
      <p className="history-muted">예수금 {formatKRW(data.cash_value)} 포함 · CMA {data.include_cma_cash?'포함':'제외'}</p>
      <p className="history-muted">예금은 표시 여부와 관계없이 비중 계산에서 제외합니다.</p>
      <WeightDriftOverview items={data.groups.filter(g=>g.group_id!=='unmapped')} preserveOrder />
      <details><summary>자산군에 합산된 종목</summary>{data.groups.filter(g=>g.group_id!=='unmapped'&&g.members.length).map(group=><div key={group.group_id}>
        <h4>{group.name}</h4>{group.members.map(member=><p key={member.asset_id}>{member.name} · {formatKRW(member.eval_amount)}
          <span className="badge" style={{marginLeft:8}}>{member.allow_buy?'신규 매수':'기존 보유 · 매수 중단'}</span>
          {!member.allow_sell&&<small> · 자동 매도 제외</small>}</p>)}
      </div>)}</details>
    </div>;
  }

  const priority = resolvePriorityBuyTarget({ allocation: data });
  const underweightSummary = priority?.underweightList?.length
    ? priority.underweightList
        .map((g, idx) => `${idx + 1}순위 ${g.name} (부족 ${formatKRW(g.shortfallKrw)})`)
        .join(' → ')
    : '';

  return (
    <div className="allocation-overview">
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: '8px' }}>
        <div>
          <p style={{ margin: 0 }}>
            <strong>⚖️ {title} 및 리밸런싱 가이드</strong> · 배분 기준 {formatKRW(data.total_value)}
          </p>
          <p className="history-muted" style={{ margin: '2px 0 0' }}>
            예수금 {formatKRW(data.cash_value)} 포함 · CMA {data.include_cma_cash ? '포함' : '제외'} · 예금은 비중 계산에서 제외
          </p>
        </div>
        {onOpenRebalance && (
          <button type="button" className="btn btn-secondary btn-sm" onClick={onOpenRebalance}>
            4번 리밸런싱 전략 열기
          </button>
        )}
      </div>

      {priority && (
        <div className={`calm-rebalance-guide ${priority.allBalanced ? 'is-balanced' : ''}`}>
          {priority.allBalanced ? (
            <span>
              <strong>정상 균형 상태:</strong> 모든 자산군이 목표 비중 ±2.0%p 이내입니다. 단기 등락과 무관하게 정기 적립 계획을 유지하세요.
            </span>
          ) : priority.hasShortfall ? (
            <span>
              <strong>적립금 투입 가이드:</strong> {underweightSummary}. 비중 초과 자산군은 매도하지 않고 신규 매수 배분으로 자연스럽게 맞춥니다.
            </span>
          ) : (
            <span>
              <strong>리밸런싱 안내:</strong> 목표 비중 대비 현재 자산군 구성 현황입니다.
            </span>
          )}
        </div>
      )}

      <WeightDriftOverview
        items={data.groups.filter((g) => g.group_id !== 'unmapped')}
        preserveOrder
        calmMode
        totalBaseKrw={data.total_value}
      />

      <details style={{ marginTop: '10px' }}>
        <summary style={{ cursor: 'pointer', color: 'var(--text-secondary)', fontSize: '0.84rem' }}>
          자산군에 합산된 종목 구성 보기
        </summary>
        {data.groups.filter((g) => g.group_id !== 'unmapped' && g.members.length).map((group) => (
          <div key={group.group_id} style={{ marginTop: '10px' }}>
            <h4>{group.name}</h4>
            {group.members.map((member) => (
              <p key={member.asset_id} style={{ margin: '4px 0', fontSize: '0.86rem' }}>
                {member.name} · {formatKRW(member.eval_amount)}
                <span className="badge" style={{ marginLeft: 8 }}>
                  {member.allow_buy ? '신규 매수' : '기존 보유 · 매수 중단'}
                </span>
                {!member.allow_sell && <small> · 자동 매도 제외</small>}
              </p>
            ))}
          </div>
        ))}
      </details>
    </div>
  );
}
