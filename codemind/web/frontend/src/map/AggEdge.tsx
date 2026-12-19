import { memo } from 'react';
import { BaseEdge, EdgeLabelRenderer, getBezierPath, type EdgeProps } from '@xyflow/react';

import type { MapEdge } from '../graph/flow';
import { useActions } from './actions';

const LANE_GAP = 26;

/** Cubic path whose control points are pushed sideways by `offset` px. */
export function lanePath(sx: number, sy: number, tx: number, ty: number, offset: number): [string, number, number] {
  const d = Math.max(60, Math.abs(tx - sx) * 0.5);
  const c1x = sx + d, c1y = sy + offset;
  const c2x = tx - d, c2y = ty + offset;
  const lx = (sx + 3 * c1x + 3 * c2x + tx) / 8;
  const ly = (sy + 3 * c1y + 3 * c2y + ty) / 8;
  return [`M ${sx},${sy} C ${c1x},${c1y} ${c2x},${c2y} ${tx},${ty}`, lx, ly];
}

export const AggEdge = memo(function AggEdge(props: EdgeProps<MapEdge>) {
  const { id, sourceX, sourceY, targetX, targetY, sourcePosition, targetPosition, data, markerEnd } = props;
  const actions = useActions();
  const lane = data?.lane ?? 0;
  const [path, lx, ly] =
    lane === 0
      ? getBezierPath({ sourceX, sourceY, targetX, targetY, sourcePosition, targetPosition })
      : lanePath(sourceX, sourceY, targetX, targetY, lane * LANE_GAP * 2);
  const style = data?.agg.style ?? 'static';
  return (
    <>
      <BaseEdge id={id} path={path} markerEnd={markerEnd} interactionWidth={12} />
      {data?.label && (
        <EdgeLabelRenderer>
          <div
            className={`cm-edge-label cm-edge-label-${style} nodrag nopan`}
            style={{ transform: `translate(-50%, -50%) translate(${lx}px, ${ly}px)` }}
            data-edge-id={id}
            onClick={(e) => {
              e.stopPropagation();
              actions.selectEdge(id);
            }}
          >
            {data.label}
          </div>
        </EdgeLabelRenderer>
      )}
    </>
  );
});

export const edgeTypes = { agg: AggEdge };
