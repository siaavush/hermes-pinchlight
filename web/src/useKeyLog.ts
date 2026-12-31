import {useCallback, useState} from 'react';

const STORAGE_KEY = 'pinchlight-keys';

/** `?keys=1` turns on an on-screen log of raw key events (for checking what the glasses send); `?keys=0` turns it off. */
function enabled() {
  const flag = new URLSearchParams(window.location.search).get('keys');
  if (flag !== null) localStorage.setItem(STORAGE_KEY, flag === '0' ? '0' : '1');
  return localStorage.getItem(STORAGE_KEY) === '1';
}

export function useKeyLog() {
  const [on] = useState(enabled);
  const [lines, setLines] = useState<string[]>([]);
  const add = useCallback(
    (line: string) => {
      if (on) setLines(previous => [...previous.slice(-9), `${(performance.now() / 1000).toFixed(1)} ${line}`]);
    },
    [on],
  );
  return {on, lines, add};
}
