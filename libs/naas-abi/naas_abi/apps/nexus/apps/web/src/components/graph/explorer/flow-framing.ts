/**
 * The margin a React Flow canvas keeps around what it frames (`fitView`), as a share of the
 * canvas. Always with its unit: a bare number is a count of pixels, so `0.12` is no margin at all.
 */
export const FLOW_PADDING = {
  /** A whole graph. */
  graph: '5%',
  /** The BFO buckets, which bring their own margin. */
  buckets: '4%',
  /** A selected node and its neighbours. */
  selection: '11%',
} as const;
