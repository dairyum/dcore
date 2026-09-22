import { useEffect, useState, useCallback, useRef } from 'react';
import { io } from 'socket.io-client';

const SOCKET_URL = import.meta.env.VITE_API_URL || 'http://localhost:5001';

export function useWebSocket() {
  const [socket, setSocket] = useState(null);
  const [connected, setConnected] = useState(false);
  const [prices, setPrices] = useState({});
  const reconnectRef = useRef(true);

  useEffect(() => {
    const newSocket = io(SOCKET_URL, {
      transports: ['websocket', 'polling'],
      withCredentials: true,
      autoConnect: true,
    });

    newSocket.on('connect', () => {
      console.log('WebSocket connected');
      setConnected(true);
      newSocket.emit('subscribe_prices', {});
    });

    newSocket.on('disconnect', (reason) => {
      console.log('WebSocket disconnected:', reason);
      setConnected(false);
    });

    newSocket.on('price_update', (data) => {
      const priceMap = {};
      data.forEach(p => {
        if (p.price !== null && p.price !== undefined) {
          priceMap[p.symbol] = {
            price: p.price,
            change_24h: p.change_24h,
            name: p.name,
            emoji: p.emoji,
            blockchain: p.blockchain,
          };
        }
      });
      setPrices(prev => ({ ...prev, ...priceMap }));
    });

    newSocket.on('connected', () => {
      newSocket.emit('subscribe_prices', {});
    });

    setSocket(newSocket);

    return () => {
      reconnectRef.current = false;
      newSocket.close();
    };
  }, []);

  const reconnect = useCallback(() => {
    if (socket) {
      socket.close();
    }
    reconnectRef.current = true;
  }, [socket]);

  return { socket, connected, prices, reconnect };
}

export function usePrice(symbol) {
  const { prices } = useWebSocket();
  return prices[symbol] || null;
}