/**
 * 목표 비중 대비 괴리율(Drift) 양방향 바 컴포넌트 (DriftBar.jsx)
 * ==============================================================
 * 중앙의 0% 기준선을 중심으로 목표 비중 초과(+)는 우측 초록색/빨간색 바로,
 * 미달(-)은 좌측 파란색 바로 시각화하여 한눈에 리밸런싱 필요 여부를 판단하게 돕습니다.
 * 
 * @param {number} props.drift - 괴리율 (%) (현재 비중 - 목표 비중)
 * @param {number} props.scaleMax - 바의 최대 표시 범위 (%)
 */

import React from 'react';
import { classifyDriftAction } from '../../utils/calmMetrics';

export default function DriftBar({ drift, scaleMax = 1.0, calmMode = false }) {
  const isPositive = drift > 0;
  const isNegative = drift < 0;
  const absDrift = Math.abs(drift);
  
  // Calculate width in pixels relative to half-width (90px)
  const maxPx = 90;
  const clampedScale = scaleMax > 0 ? scaleMax : 1.0;
  const widthPx = Math.min(maxPx, Math.round((absDrift / clampedScale) * maxPx));
  
  const formattedDrift = `${isPositive ? '+' : ''}${drift.toFixed(1)}%`;
  const action = calmMode ? classifyDriftAction(drift) : null;
  const colorClass = calmMode
    ? (action.status === 'under' ? 'var(--drift-under)' : action.status === 'balanced' ? 'var(--drift-balanced)' : 'var(--drift-over)')
    : (isPositive ? 'var(--color-profit)' : isNegative ? 'var(--color-loss)' : 'var(--text-muted)');
  const fillTone = calmMode && action.status === 'balanced' ? 'balanced' : '';

  return (
    <div className={`drift-bar-container${calmMode ? ' is-calm-drift' : ''}`}>
      <div className="drift-label" style={{ color: colorClass }}>
        {calmMode ? `${action.status === 'under' ? '부족 ' : action.status === 'over' ? '초과 ' : '정상 '}${formattedDrift}` : formattedDrift}
      </div>
      <div className="drift-track">
        <div className="drift-center-line" />
        {isPositive && (
          <div 
            className={`drift-bar-fill positive${fillTone ? ` ${fillTone}` : ''}`} 
            style={{ width: `${widthPx}px` }} 
          />
        )}
        {isNegative && (
          <div 
            className={`drift-bar-fill negative${fillTone ? ` ${fillTone}` : ''}`} 
            style={{ width: `${widthPx}px` }} 
          />
        )}
      </div>
      <div className="drift-ticks">
        <span>-{clampedScale.toFixed(1)}%</span>
        <span>0</span>
        <span>+{clampedScale.toFixed(1)}%</span>
      </div>
    </div>
  );
}
