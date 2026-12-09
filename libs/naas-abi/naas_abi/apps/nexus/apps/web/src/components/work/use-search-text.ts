'use client';

/**
 * The board's search text: the field keeps what is typed, and the URL (`q`) gets it after a
 * short pause. The field never reads its value back from the URL while a person types: a key
 * that comes before the last navigation is done is not lost.
 *
 * - A change writes after `delay`; another change in that time starts the wait again. An empty
 *   text (a clear, Escape) is written at once.
 * - When the URL's value changes, it is one of the values this hook wrote (an echo: the
 *   field keeps its text), or a change from somewhere else (Back, a link, another key): the
 *   field takes it, and a write that waits is dropped.
 */
import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react';

/** The pause after the last key before the URL gets the text. */
export const SEARCH_WRITE_DELAY_MS = 250;

export function useSearchText(
  fromUrl: string,
  write: (text: string) => void,
  delay: number = SEARCH_WRITE_DELAY_MS,
): [string, (text: string) => void] {
  const [text, setText] = useState(fromUrl);
  // The newest `write` (it reads the page's newest query): a write that waited uses it.
  const writer = useRef(write);
  useLayoutEffect(() => {
    writer.current = write;
  });
  const url = useRef(fromUrl);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  /** The values written that the URL has not given back yet, oldest first. */
  const echoes = useRef<string[]>([]);

  const cancel = () => {
    if (timer.current !== null) clearTimeout(timer.current);
    timer.current = null;
  };

  useEffect(() => {
    url.current = fromUrl;
    const at = echoes.current.indexOf(fromUrl);
    if (at >= 0) {
      // Our own write is back (and the ones before it are done).
      echoes.current = echoes.current.slice(at + 1);
      return;
    }
    echoes.current = [];
    cancel();
    setText(fromUrl);
  }, [fromUrl]);

  useEffect(() => cancel, []);

  const change = useCallback(
    (next: string) => {
      setText(next);
      cancel();
      const send = () => {
        timer.current = null;
        // The same as the URL with nothing on its way: nothing to write.
        if (next === url.current && echoes.current.length === 0) return;
        echoes.current.push(next);
        writer.current(next);
      };
      if (next === '') send();
      else timer.current = setTimeout(send, delay);
    },
    [delay],
  );

  return [text, change];
}
