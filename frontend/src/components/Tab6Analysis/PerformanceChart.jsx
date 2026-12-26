import React, { useEffect, useMemo, useRef, useState } from 'react';
import { performanceSeries, performanceValue, performanceAxisValue, performanceDomain, performanceDay,
  dailyPerformanceSeries, dailyPerformanceSegments,performanceChartLayout,nearestPerformanceRecord } from '../../utils/performanceChart';
import {profitColor,signedProfit,splitProfitSegment,zeroReference} from '../../utils/profitChartSignals';
import {ProfitStatus,ZeroLine,SignedSelection} from '../common/ProfitChartSignals';
import {realizedDayProfit,saleProfit} from '../../utils/realizedReport';
import './PerformanceSales.css';

function SelectedDayProfit({row, includesOpeningProfit}) {
  const cumulativeProfit = includesOpeningProfit ? row.value : row.profit;
  const comparison = row.comparison;
  const interval = comparison && !comparison.consecutive;
  const rate = row.twr_interval;
  const sameStart = rate?.start === comparison?.date;
  return <div className="performance-day-profits" role="group" aria-label="선택일 운용손익" aria-live="polite" aria-atomic="true">
    <div>
      <span>{interval ? '평가일 간 운용손익' : '하루 운용손익'}</span>
      <div className="performance-day-values">
        <strong style={{color:profitColor(comparison?.profit)}}>{signedProfit(comparison?.profit, 'profit')}</strong>
        {rate && <span>
          {sameStart && !interval ? '하루 수익률' : '평가일 간 수익률'}{' '}
          <strong style={{color:profitColor(rate.pct)}}>{signedProfit(rate.pct, 'return_pct')}</strong>
        </span>}
      </div>
      <small>{comparison ? <>직전 평가일 <time>{comparison.date}</time>{interval && ' · 평가 기록 사이'}</> : '직전 평가 기록 없음'}</small>
      {rate && !sameStart && <small>수익률 기준일 <time>{rate.start}</time></small>}
    </div>
    <div>
      <span>{includesOpeningProfit ? '기준일 이전 손익 포함 누적손익' : '기준일부터 누적손익'}</span>
      <strong style={{color:profitColor(cumulativeProfit)}}>{signedProfit(cumulativeProfit, 'profit')}</strong>
      <small>선택일 <time>{row.label}</time></small>
    </div>
  </div>;
}

function SaleDay({day, rows, missingEvaluation = false}) {
  const {amount, label} = realizedDayProfit(rows);
  const sameAsset = rows.every(row => row.asset_id === rows[0].asset_id);
  const name = sameAsset
    ? rows[0].asset_name + ' ' + rows.reduce((total,row) => total+row.quantity,0).toLocaleString('ko-KR') + '주 매도'
    : rows.length + '건 매도';
  const describe = value => value == null ? '원가 확인 필요' : performanceValue(value, 'profit');
  return <div className="performance-sale-day">
    <div className="performance-sale-summary">
      <div><span className="performance-sale-eyebrow"><time>{day}</time> · 실현 매도손익</span><strong>{name}</strong></div>
      <div><strong style={{color:profitColor(amount)}}>{describe(amount)}</strong>{amount != null && <small>{label}</small>}</div>
    </div>
    {missingEvaluation && <small>이 날짜의 평가 기록이 없습니다.</small>}
    {rows.length > 1 && <details><summary>매도 내역 {rows.length}건</summary>
      <ul>{rows.map(row => {
        const profit = saleProfit(row);
        return <li key={row.trade_id}>{row.asset_name} {row.quantity}주 · {describe(profit.amount)}{profit.amount != null && ' · '+profit.label}</li>;
      })}</ul>
    </details>}
  </div>;
}

export default function PerformanceChart({ reports = [], dailyReports = [], baselineDate, baselineHoldingProfit, sales, salesError, timeWeighted = false, viewMode = 'detailed' }) {
  const isCalm = viewMode === 'calm';
  const [kind, setKind] = useState(dailyReports.length ? '일' : '월');
  const [metric, setMetric] = useState(() => (isCalm && dailyReports.length ? 'principal_vs_value' : 'return_pct'));
  useEffect(() => {
    setMetric((prev) => {
      if (isCalm && kind === '일') return prev === 'return_pct' ? 'principal_vs_value' : prev;
      return prev === 'principal_vs_value' ? 'return_pct' : prev;
    });
  }, [isCalm, kind]);
  const [includeOpeningProfit, setIncludeOpeningProfit] = useState(false);
  const [year, setYear] = useState('latest');
  const [range, setRange] = useState('auto');
  const [selectedKey, setSelectedKey] = useState(null);
  const [containerWidth, setContainerWidth] = useState(560);
  const {width,compact,left,right,top,bottom,height}=performanceChartLayout(containerWidth);
  const effectiveRange=range==='auto'?(compact?'30':'90'):range;
  const chartRef = useRef(null);
  const years = [...new Set(reports.filter(row => row.kind === '월').map(row => row.label.slice(0, 4)))].sort();
  const selectedYear = years.includes(year) ? year : years.at(-1);
  const daily = kind === '일';
  const metricField = timeWeighted && metric === 'return_pct' ? 'twr_pct' : metric;
  const showOpeningOption = daily && metric === 'profit';
  const baselinePeriodProfit = dailyReports.find(row => row.label === baselineDate && row.start === baselineDate)?.profit;
  const canIncludeOpeningProfit = Number.isFinite(baselineHoldingProfit) && Number.isFinite(baselinePeriodProfit);
  const includesOpeningProfit = showOpeningOption && includeOpeningProfit && canIncludeOpeningProfit;
  const profitOffset = includesOpeningProfit ? baselineHoldingProfit - baselinePeriodProfit : 0;
  const series = daily
    ? dailyPerformanceSeries(dailyReports, metricField, effectiveRange, profitOffset)
    : performanceSeries(reports, kind, metricField, selectedYear);
  const warningFor = row => metricField === 'twr_pct' ? row.twr_warning :
    !timeWeighted || row.ledger_unconfirmed ? row.warning : '';
  const selected = series.find(row => row.key === selectedKey) || series.at(-1);
  const salesByDay = useMemo(() => {
    const grouped = new Map();
    for (const sale of sales || []) {
      if (!grouped.has(sale.trade_date)) grouped.set(sale.trade_date, []);
      grouped.get(sale.trade_date).push(sale);
    }
    return grouped;
  }, [sales]);
  const shownDays = new Set(daily ? series.map(row => row.label) : []);
  const selectedSales = daily ? salesByDay.get(selected?.label) : null;
  const hasSaleMarks = daily && series.some(row => salesByDay.has(row.label));
  const lastReportDay = performanceDay(series.at(-1)?.label);
  const minSaleDay = daily && Number.isFinite(lastReportDay) && effectiveRange !== 'all'
    ? lastReportDay - Number(effectiveRange) + 1 : -Infinity;
  const salesWithoutEvaluation = daily || !dailyReports.length
    ? [...salesByDay.keys()].filter(day => (!baselineDate || day >= baselineDate) &&
      performanceDay(day) >= minSaleDay && !shownDays.has(day)).sort().reverse()
    : [];
  const [minimum, maximum] = performanceDomain(series, metric);
  const hasSeries = series.length > 0;
  useEffect(() => {
    if (!chartRef.current) return;
    const observer = new ResizeObserver(entries => setContainerWidth(Math.floor(entries[0].contentRect.width)));
    observer.observe(chartRef.current);
    return () => observer.disconnect();
  }, [hasSeries]);
  const firstDay = series.length ? performanceDay(series[0].label) : 0;
  const daySpan = daily && series.length ? performanceDay(series.at(-1).label) - firstDay : 0;
  const y = value => bottom - (value - minimum) / (maximum - minimum) * (bottom - top);
  const zero = y(0);
  const slot = (right - left) / Math.max(1, series.length);
  const dailyX = row => daySpan ? left + (performanceDay(row.label) - firstDay) / daySpan * (right - left) : (left + right) / 2;
  const selectedIndex = series.findIndex(row => row.key === selected?.key);
  const selectedX = daily && selected ? dailyX(selected) : left + slot * (selectedIndex + 0.5);
  const navigateRecord = row => { if(row)setSelectedKey(row.key); };
  const selectAtPointer=event=>{
    if(!event.detail)return;
    const rect=event.currentTarget.getBoundingClientRect();
    const x=(event.clientX-rect.left)/rect.width*width;
    navigateRecord(nearestPerformanceRecord(series,x,left,right,daily));
  };
  const chooseKind = value => { setKind(value); setSelectedKey(null); if (value !== '일' && (metric === 'value_krw' || metric === 'principal_vs_value')) setMetric('return_pct'); };
  const chooseMetric = value => setMetric(value);
  const dualPrincipalValue = daily && metric === 'principal_vs_value';
  const metricLabel = dualPrincipalValue
    ? '누적 투입 원금(시작기준+순입금) vs 총 평가액'
    : metric === 'value_krw' ? '평가액' : metric === 'return_pct'
    ? timeWeighted
      ? daily ? '종가 기준 누적 시간가중 수익률' : '종가 기준 기간 시간가중 수익률'
      : daily ? '기준일부터 누적 금액가중 수익률' : '금액가중 기간 수익률'
    : daily ? (includesOpeningProfit ? '기준일 이전 손익 포함 누적 손익' : '기준일부터 누적 손익') : '기간 손익';
  const tooltipWidth=Math.min(210,right-left);
  const tooltipX=Math.max(left,Math.min(right-tooltipWidth,selectedX-tooltipWidth/2));
  const segments = daily ? dailyPerformanceSegments(series) : [];
  const signed=metric!=='value_krw'&&!dualPrincipalValue;
  const reference=dualPrincipalValue?null:zeroReference(minimum,maximum,metric,series.map(r=>r.value));
  const latest=series.at(-1);
  const ticks = [];
  if (daily && series.length) {
    ticks.push(series[0]);
    for (const row of series.slice(1, -1)) {
      if (dailyX(row) - dailyX(ticks.at(-1)) >= 80 && dailyX(series.at(-1)) - dailyX(row) >= 80) ticks.push(row);
    }
    if (series.length > 1) ticks.push(series.at(-1));
  }

  return <section className="performance-chart" aria-label="기간 성과 그래프">
    <h3>기간 성과 그래프</h3>
    <div className="performance-chart-controls">
      <div role="group" aria-label="성과 그래프 기간">
        <button type="button" className="btn btn-secondary btn-sm" aria-pressed={daily} onClick={() => chooseKind('일')}>일별 추이</button>
        <button type="button" className="btn btn-secondary btn-sm" aria-pressed={kind === '월'} onClick={() => chooseKind('월')}>월별</button>
        <button type="button" className="btn btn-secondary btn-sm" aria-pressed={kind === '연'} onClick={() => chooseKind('연')}>연간</button>
      </div>
      <div role="group" aria-label="성과 그래프 지표">
        {daily && isCalm && <button type="button" className="btn btn-secondary btn-sm" aria-pressed={metric === 'principal_vs_value'} onClick={() => chooseMetric('principal_vs_value')}>원금 vs 평가액</button>}
        <button type="button" className="btn btn-secondary btn-sm" aria-pressed={metric === 'return_pct'} onClick={() => chooseMetric('return_pct')}>수익률 (%)</button>
        <button type="button" className="btn btn-secondary btn-sm" aria-pressed={metric === 'profit'} onClick={() => chooseMetric('profit')}>손익 (원)</button>
        {daily && <button type="button" className="btn btn-secondary btn-sm" aria-pressed={metric === 'value_krw'} onClick={() => chooseMetric('value_krw')}>평가액 (원)</button>}
      </div>
      {kind === '월' && years.length > 0 && <label>연도 <select aria-label="성과 그래프 연도" className="input-select" value={selectedYear}
        onChange={event => { setYear(event.target.value); setSelectedKey(null); }}>{years.map(item => <option key={item} value={item}>{item}년</option>)}</select></label>}
      {daily && <label>표시 범위 <select aria-label="일별 그래프 표시 범위" className="input-select" value={range}
        onChange={event => { setRange(event.target.value); setSelectedKey(null); }}>
        <option value="auto">기본 · 최근 {compact?30:90}일</option><option value="30">최근 기록일 기준 30일</option><option value="90">최근 기록일 기준 90일</option>
        <option value="365">최근 기록일 기준 1년</option><option value="all">전체 기록</option>
      </select></label>}
      {showOpeningOption && <label>
        <input type="checkbox" checked={includesOpeningProfit} disabled={!canIncludeOpeningProfit}
          onChange={event => setIncludeOpeningProfit(event.target.checked)} />
        기준일 이전 손익 포함
      </label>}
    </div>
    <p className="performance-chart-caption">{compact && !timeWeighted && daily && metric==='return_pct'?'기준일부터 누적 수익률':metricLabel}
      {daily && baselineDate && <small className="performance-chart-baseline">기준일 <time dateTime={baselineDate}>{baselineDate}</time></small>}
    </p>
    {showOpeningOption && (canIncludeOpeningProfit
      ? includesOpeningProfit && <p className="performance-chart-note">기준일 보유자산 손익 {signedProfit(baselineHoldingProfit, 'profit')}에 이후 운용손익을 더해 표시합니다.</p>
      : <p className="performance-chart-note">기준일 손익 기록이 있어야 시작 손익을 포함할 수 있습니다.</p>)}
    {hasSaleMarks && <p className="performance-sale-legend"><span aria-hidden="true">◆</span> 매도일 · 날짜를 선택하면 실현손익을 볼 수 있습니다.</p>}
    {(daily || !dailyReports.length) && salesError && <p className="performance-chart-note" role="status">매도 기록을 갱신하지 못했습니다.{sales && ' 이전 조회 결과를 표시합니다.'}</p>}
    {!series.length ? <p>표시할 기간 성과 기록이 없습니다. 시작 기준 등록 이후의 평가 기록을 확인해주세요.</p> : <>
      {!daily&&signed&&latest&&<ProfitStatus profit={latest.profit} rate={timeWeighted?latest.twr_pct:latest.return_pct} caption={`최근 기간 · ${latest.label}`}/>}
      {selected && <p className="performance-chart-value" aria-live="polite" aria-atomic="true">
        <span>{selected.label} · </span>
        {dualPrincipalValue ? (
          <span>
            투입 원금 <strong>{performanceValue(selected.principal_krw, 'principal_vs_value')}</strong>
            {' · '}총 평가액 <strong style={{ color: 'var(--calm-eval-stroke)' }}>{performanceValue(selected.value, 'principal_vs_value')}</strong>
          </span>
        ) : (
          <SignedSelection value={selected.value} metric={metric}>{performanceValue(selected.value, metric)}</SignedSelection>
        )}
      </p>}
      <div ref={chartRef} className="performance-chart-scroll" role="region" aria-label={`기간 성과 ${daily ? '연결선' : '막대'}그래프, 선택 기간 전체 표시`} tabIndex={0}>
        <svg viewBox={`0 0 ${width} ${height}`} style={{height}} onClick={selectAtPointer} role="group" aria-label={`${daily ? '일별 누적' : kind === '월' ? `${selectedYear}년 월별` : '연간'} ${metricLabel} 그래프`}>
          {(compact?[0,0.5,1]:[0,0.25,0.5,0.75,1]).map(factor=><text key={`axis-${factor}`} x={left-8} y={y(minimum+factor*(maximum-minimum))+4} textAnchor="end" fill="var(--text-secondary)" fontSize={compact?10:11}>{performanceAxisValue(minimum+factor*(maximum-minimum),metric,maximum-minimum).replaceAll(' ','')}</text>)}
          <rect x={left} y={top} width={right-left} height={bottom-top} fill="transparent"/>
          {(compact?[0,0.5,1]:[0,0.25,0.5,0.75,1]).map(factor => <g key={factor}>
            <line x1={left} x2={right} y1={y(minimum + factor * (maximum - minimum))} y2={y(minimum + factor * (maximum - minimum))} stroke="var(--border-color)" strokeWidth={factor === 0.5 && metric !== 'value_krw' && !dualPrincipalValue ? 2 : 1} />
          </g>)}
          <ZeroLine reference={reference} left={left} right={right} y={zero} top={top} bottom={bottom}/>
          {daily ? <>
            {selected && <line x1={selectedX} x2={selectedX} y1={top} y2={bottom} stroke="var(--accent-primary)" strokeDasharray="3 3" />}
            {dualPrincipalValue ? <>
              {segments.map((segment) => (
                <g key={`dual-${segment.to.key}`}>
                  <path
                    d={`M ${dailyX(segment.from)} ${bottom} L ${dailyX(segment.from)} ${y(segment.from.value)} L ${dailyX(segment.to)} ${y(segment.to.value)} L ${dailyX(segment.to)} ${bottom} Z`}
                    fill="var(--calm-eval-fill)"
                  />
                  {segment.from.principal_krw != null && segment.to.principal_krw != null && (
                    <>
                      <path
                        d={`M ${dailyX(segment.from)} ${bottom} L ${dailyX(segment.from)} ${y(segment.from.principal_krw)} L ${dailyX(segment.to)} ${y(segment.to.principal_krw)} L ${dailyX(segment.to)} ${bottom} Z`}
                        fill="var(--calm-principal-fill)"
                      />
                      <line
                        x1={dailyX(segment.from)}
                        x2={dailyX(segment.to)}
                        y1={y(segment.from.principal_krw)}
                        y2={y(segment.to.principal_krw)}
                        stroke="var(--calm-principal-stroke)"
                        strokeWidth="2.1"
                        strokeDasharray="5 4"
                      />
                    </>
                  )}
                  <line
                    x1={dailyX(segment.from)}
                    x2={dailyX(segment.to)}
                    y1={y(segment.from.value)}
                    y2={y(segment.to.value)}
                    stroke="var(--calm-eval-stroke)"
                    strokeWidth="2.6"
                  />
                </g>
              ))}
            </> : segments.flatMap(segment => {
              const from={x:dailyX(segment.from),value:segment.from.value},to={x:dailyX(segment.to),value:segment.to.value};
              const parts=signed?splitProfitSegment(from,to):[{from,to,color:'var(--accent-primary)'}];
              return parts.map((part,i)=><line key={`${segment.to.key}-${i}`} x1={part.from.x} x2={part.to.x} y1={y(part.from.value)} y2={y(part.to.value)} stroke={part.color} strokeWidth="2.5"/>);
            })}
            {series.map((row, index) => {
              const x = dailyX(row), pointY = row.value === null ? top : y(row.value);
              const saleCount = salesByDay.get(row.label)?.length || 0;
              const label = `${row.label} ${metricLabel} ${performanceValue(row.value, metric)}${saleCount ? ' · 매도 '+saleCount+'건' : ''}`;
              return <g key={row.key} role="button" tabIndex={0} aria-label={label} aria-pressed={selected?.key === row.key}
                className="performance-chart-point" onClick={event => {event.stopPropagation();setSelectedKey(row.key);}} onFocus={() => setSelectedKey(row.key)}
                onKeyDown={event => {
                  if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); setSelectedKey(row.key); }
                  if (event.key === 'ArrowLeft' || event.key === 'ArrowRight') {
                    event.preventDefault();
                    const target = series[Math.max(0, Math.min(series.length - 1, index + (event.key === 'ArrowLeft' ? -1 : 1)))];
                    navigateRecord(target);
                    const siblings = event.currentTarget.parentElement.querySelectorAll('.performance-chart-point');
                    siblings[series.indexOf(target)]?.focus();
                  }
                }}>
                <title>{`${label}${warningFor(row) ? ` · ${warningFor(row)}` : ''}`}</title>
                {!compact && <circle cx={x} cy={pointY} r="22" fill="transparent" pointerEvents="all" />}
                {row.value === null ? <text x={x} y={pointY + 4} textAnchor="middle" fill="var(--text-secondary)" fontSize="12">×</text>
                  : (!compact || series.length<=12 || selected?.key===row.key || index===0 || index===series.length-1) && <circle cx={x} cy={pointY} r={selected?.key === row.key ? 6 : 4} fill={signed?profitColor(row.value):'var(--accent-primary)'} stroke={signed?profitColor(row.value):'var(--accent-primary)'} strokeWidth="2" />}
                {saleCount > 0 && <g aria-hidden="true" transform={`translate(${x},${bottom+13})`}>
                  <rect x="-12" y="-11" width="24" height="22" fill="transparent" pointerEvents="all"/>
                  <path className="performance-sale-marker" d="M 0 -5 L 5 0 L 0 5 L -5 0 Z"/>
                </g>}
              </g>;
            })}
            {ticks.map(row => <text key={row.key} x={dailyX(row)} y={bottom + 35}
              textAnchor={row === series[0] ? 'start' : row === series.at(-1) ? 'end' : 'middle'}
              fill="var(--text-secondary)" fontSize="11">{(compact?row.label.slice(5):row.label.slice(2)).replaceAll('-', '/')}</text>)}
            {!compact && selectedKey && selected && <g className="performance-chart-tooltip" pointerEvents="none"
              transform={`translate(${tooltipX},${Math.max(8, (selected.value === null ? top : y(selected.value)) - 66)})`}>
              <rect width={tooltipWidth} height="54" rx="8" fill="var(--bg-surface)" stroke="var(--accent-primary)" />
              <text x={tooltipWidth / 2} y="20" textAnchor="middle" fill="var(--text-secondary)" fontSize="12">{selected.label}</text>
              <text x={tooltipWidth / 2} y="40" textAnchor="middle" fill="var(--text-primary)" fontSize="14" fontWeight="700">{performanceValue(selected.value, metric)}</text>
            </g>}
          </> : series.map((row, index) => {
            const x = left + slot * (index + 0.5);
            const color = row.value > 0 ? 'var(--color-profit)' : row.value < 0 ? 'var(--color-loss)' : 'var(--text-secondary)';
            const label = `${row.label} ${performanceValue(row.value, metric)}${warningFor(row) ? ` · ${warningFor(row)}` : ''}`;
            return <g key={row.key} role="button" tabIndex={0} aria-label={label} aria-pressed={selected?.key === row.key}
              className="performance-chart-period" onClick={() => setSelectedKey(row.key)} onFocus={() => setSelectedKey(row.key)}
              onKeyDown={event => { if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); setSelectedKey(row.key); } }}>
              <title>{label}</title>
              <rect x={x - slot / 2 + 4} y={top - 20} width={Math.max(1,slot - 8)} height={bottom - top + 108} rx="8"
                fill={selected?.key === row.key ? 'var(--bg-surface)' : 'transparent'} stroke={selected?.key === row.key ? 'var(--accent-primary)' : 'transparent'} />
              {row.value === null ? <text x={x} y={zero - 10} textAnchor="middle" fill="var(--text-secondary)" fontSize="12">계산 대기</text>
                : row.value === 0 ? <line x1={x - 18} x2={x + 18} y1={zero} y2={zero} stroke={color} strokeWidth="3" />
                : <rect x={x - Math.min(40, slot * 0.4) / 2} y={Math.min(y(row.value), zero)} width={Math.min(40, slot * 0.4)} height={Math.abs(y(row.value) - zero)}
                  fill={color} fillOpacity={0.85} stroke={color} rx="3" />}
              {!compact && row.value !== null && <text x={x} y={row.value >= 0 ? y(row.value) - 9 : y(row.value) + 17} textAnchor="middle" fill={color} fontSize="11">{performanceValue(row.value, metric, true)}</text>}
              {(!compact || index%Math.max(1,Math.ceil(series.length/4))===0 || index===series.length-1) && <text x={x} y={bottom + 35} textAnchor="middle" fill="var(--text-primary)" fontSize={compact?10:12}>{compact && kind==='월'?`${row.label.slice(5)}월`:row.label}</text>}
              {!compact && <text x={x} y={bottom + 57} textAnchor="middle" fill="var(--text-secondary)" fontSize="10">{row.ongoing ? `${row.end.slice(5).replace('-', '/')}까지` : row.partial ? '시작 기준 이후' : ''}</text>}
            </g>;
          })}
        </svg>
      </div>
      {daily && selected && <SelectedDayProfit row={selected} includesOpeningProfit={includesOpeningProfit}/>}
      {selectedSales && <SaleDay day={selected.label} rows={selectedSales}/>}
      {selected && <div className="performance-chart-detail">
        {daily && <div className="performance-chart-controls" role="group" aria-label="일별 기록 선택">
          <button type="button" className="btn btn-secondary btn-sm" disabled={selectedIndex <= 0}
            onClick={() => navigateRecord(series[selectedIndex - 1])}>이전 기록</button>
          <button type="button" className="btn btn-secondary btn-sm" disabled={selectedIndex >= series.length - 1}
            onClick={() => navigateRecord(series[selectedIndex + 1])}>다음 기록</button>
        </div>}
        {selected.flow_count>0 && <p>외부 입출금 {selected.flow_count}건 반영</p>}
        <details><summary>선택한 기록 상세</summary>
        <p>{selected.start} ~ {selected.end}{selected.partial && ' · 시작 기준 등록 이후'}{selected.ongoing && ' · 최근 평가일까지'}</p>
        {daily && <p>평가액 {performanceValue(selected.value_krw, 'value_krw')} · 누적 순입금 {performanceValue(selected.net_flow, 'profit')} · {includesOpeningProfit ? '기준일부터 누적 손익' : '누적 손익'} {performanceValue(selected.profit, 'profit')}</p>}
        {daily && selected.twr_interval?.warning && <p>선택일 수익률 · {selected.twr_interval.warning}</p>}
        {timeWeighted && <p>기존 금액가중 수익률 (XIRR) {performanceValue(selected.return_pct ?? null, 'return_pct')}
          {selected.warning && <> · {selected.warning}</>}</p>}
        {daily && selected.recorded_at && <p>마지막 기록 시각 {new Date(selected.recorded_at).toLocaleString('ko-KR', { timeZone: 'Asia/Seoul' })} (한국 시간)</p>}
        {daily && <p>평가 기준 {selected.record_kind === 'close' ? '정규장 종가' : selected.record_kind === 'baseline' ? selected.baseline_kind === 'closing_baseline' ? '종가 기준 시작 평가액' : '시작 기준 등록 시점' : '이전 조회 시점 기록'}</p>}
        {daily && selected.fx && <p>적용 환율 {Number(selected.fx.rate).toLocaleString('ko-KR')} 원/USD{selected.fx.published_at
          ? ` · 고시 ${new Date(selected.fx.published_at).toLocaleString('ko-KR', {timeZone:'Asia/Seoul'})}`
          : selected.fx.collected_at ? ` · 저장 ${new Date(selected.fx.collected_at).toLocaleString('ko-KR', {timeZone:'Asia/Seoul'})}` : ''}</p>}
        {daily && selected.ledger_at && <p>장부 수집 시각 {new Date(selected.ledger_at).toLocaleString('ko-KR', {timeZone:'Asia/Seoul'})} (한국 시간)</p>}
        {daily && selected.closes?.length>0 && <details><summary>종가 날짜·출처 확인</summary>{selected.closes.map(c=><p key={c.id}>{c.ticker || '예금'} · {c.price_date} · {c.source}</p>)}</details>}
        </details>
        {warningFor(selected) && <p role="status">{warningFor(selected)}</p>}
        {selected.ongoing && <p className="history-muted">진행 중인 기간 · 최근 평가일까지의 성과입니다.</p>}
      </div>}
      <details><summary>그래프 보는 법</summary>
      <p>{daily ? '점을 선택하면 해당 날짜의 값을 확인할 수 있습니다. ' + (includesOpeningProfit ? '손익은 기준일 보유자산 손익에 이후 운용손익을 더한 값입니다. ' : '수익률·손익은 시작 기준일부터의 누적 성과입니다. ') + '표시 범위를 바꿔도 계산 기준일은 바뀌지 않습니다.' : '양수는 위쪽, 음수는 아래쪽으로 표시합니다. 막대를 선택하면 해당 기간의 상세 값을 확인할 수 있습니다.'}</p>
      {daily && <p>하루 운용손익은 직전 평가일부터의 평가액 변화에서 그 사이 외부 순입금을 뺀 값입니다. 매도 실현손익은 별도 표시합니다.</p>}
      <p className="performance-chart-note">{daily ? '종가 기록은 연속된 거래일 사이에 선을 연결합니다. 주말·휴장일은 건너뛰고, 누락된 거래일과 계산 대기 구간은 연결하지 않습니다. 하루만 기록되면 점 하나가 표시됩니다. 평가액은 입출금으로도 변하므로 수익률과 다릅니다. 기존 조회 기록은 날짜별 상세의 평가 기준으로 구분합니다.' : '계산 대기는 0%·0원으로 표시하지 않습니다. 진행 중인 기간은 최근 평가일까지 표시하며, 정확한 금액과 계산 상태는 아래 표에서 확인할 수 있습니다.'}</p>
      {daily && !series.some(row => row.value !== null) && <p>계산 대기 사유는 선택한 기록에서 확인할 수 있습니다.</p>}
      <p>외부 입출금 기록이 없으면 입출금 없음으로 계산합니다. 실제 입출금이 있을 때만 5번 탭에 기록하면 날짜·금액이 자동 반영됩니다.</p>
      </details>
    </>}
    {salesWithoutEvaluation.length > 0 && <div aria-label="평가 기록 없는 매도일">
      <SaleDay day={salesWithoutEvaluation[0]} rows={salesByDay.get(salesWithoutEvaluation[0])} missingEvaluation/>
      {salesWithoutEvaluation.length > 1 && <details><summary>평가 기록 없는 다른 매도일 {salesWithoutEvaluation.length - 1}일</summary>
        {salesWithoutEvaluation.slice(1).map(day => <SaleDay key={day} day={day} rows={salesByDay.get(day)} missingEvaluation/>)}
      </details>}
    </div>}
  </section>;
}
