import { useDirection } from '@radix-ui/react-direction';

/**
 * Where a React Flow canvas puts its controls and minimap. The canvas reads left to right in every
 * language (#2241, D3); its controls and minimap swap corners with the page.
 */
export function useFlowCorners(): { controls: 'bottom-left' | 'bottom-right'; minimap: 'bottom-left' | 'bottom-right' } {
  const rtl = useDirection() === 'rtl';
  return rtl ? { controls: 'bottom-right', minimap: 'bottom-left' } : { controls: 'bottom-left', minimap: 'bottom-right' };
}
