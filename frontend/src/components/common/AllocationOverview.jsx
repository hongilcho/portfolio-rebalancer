import React from 'react';
import WeightDriftOverview from '../Tab1Dashboard/WeightDriftOverview';
import {formatKRW} from '../../utils/formatters';

export default function AllocationOverview({data,title='자산군별 목표 대비 비중'}) {
  if(!data)return null;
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
