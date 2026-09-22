import { useEffect, useState, useRef, useCallback } from 'react';
import { io } from 'socket.io-client';

const SOCKET_URL = import.meta.env.VITE_API_URL || 'http://localhost:5001';

export function useRealtimeEvents({ limit = 30 } = {}) {
  const [connected, setConnected] = useState(false);
  const [blocks, setBlocks] = useState([]);
  const [txs, setTxs] = useState([]);
  const limitRef = useRef(limit);

  useEffect(() => { limitRef.current = limit }, [limit]);

  const handleEvent = useCallback((evt) => {
    if (!evt || !evt.kind || !evt.data) return;
    if (evt.kind === 'block') {
      setBlocks(prev => {
        const next = [evt.data, ...prev.filter(b => String(b.block_number) !== String(evt.data.block_number))];
        return next.slice(0, limitRef.current);
      });
    } else if (evt.kind === 'tx') {
      setTxs(prev => {
        const next = [evt.data, ...prev.filter(t => t.tx_hash !== evt.data.tx_hash)];
        return next.slice(0, limitRef.current);
      });
    }
  }, []);

  useEffect(() => {
    const socket = io(SOCKET_URL, {
      transports: ['websocket', 'polling'],
      withCredentials: true,
      autoConnect: true,
    });

    socket.on('connect', () => {
      setConnected(true);
      socket.emit('subscribe_prices', {});
    });
    socket.on('disconnect', () => setConnected(false));
    socket.on('realtime_event', handleEvent);

    return () => socket.close();
  }, [handleEvent]);

  const clear = useCallback(() => {
    setBlocks([]);
    setTxs([]);
  }, []);

  return { connected, blocks, txs, clear };
}
