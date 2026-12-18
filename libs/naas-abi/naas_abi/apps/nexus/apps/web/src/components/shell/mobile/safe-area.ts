import type { CSSProperties } from 'react';

// The page covers the whole screen (`viewport-fit=cover` in the root layout): the phone
// shell pads what the notch and the home indicator cover.

/** Clears the notch of a phone in landscape. */
export const PHONE_SIDE_INSETS: CSSProperties = {
  paddingLeft: 'env(safe-area-inset-left, 0px)',
  paddingRight: 'env(safe-area-inset-right, 0px)',
};

/** Clears the notch and the status bar of a phone held upright. */
export const PHONE_TOP_INSET: CSSProperties = { paddingTop: 'env(safe-area-inset-top, 0px)' };

/** Clears the home indicator. */
export const PHONE_BOTTOM_INSET: CSSProperties = { paddingBottom: 'env(safe-area-inset-bottom, 0px)' };

/** A bottom sheet: the home indicator and, in landscape, the notch. */
export const PHONE_SHEET_INSETS: CSSProperties = { ...PHONE_SIDE_INSETS, ...PHONE_BOTTOM_INSET };
