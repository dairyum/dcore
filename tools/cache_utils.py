# tools/cache_utils.py - Utilidades de caché con límites
from collections import OrderedDict
import time
import asyncio
import logging

log = logging.getLogger("cache_utils")


class LRUCache:
    """
    Cache LRU (Least Recently Used) con límite de tamaño.
    Elimina automáticamente las entradas más antiguas cuando se alcanza el límite.
    """
    
    def __init__(self, max_size: int = 1000):
        self.max_size = max_size
        self._cache = OrderedDict()
        self._lock = asyncio.Lock()
    
    def get(self, key, default=None):
        """Obtiene valor por clave. Mueve al final (más reciente)."""
        if key in self._cache:
            self._cache.move_to_end(key)
            return self._cache[key]
        return default
    
    def __getitem__(self, key):
        result = self.get(key)
        if result is None:
            raise KeyError(key)
        return result
    
    def __setitem__(self, key, value):
        """Agrega o actualiza entrada. Elimina la más vieja si excede límite."""
        if key in self._cache:
            self._cache.move_to_end(key)
        self._cache[key] = value
        
        # Eliminar entradas viejas si excede el límite
        while len(self._cache) > self.max_size:
            oldest_key, oldest_value = self._cache.popitem(last=False)
            log.debug(f"LRU evicted: {oldest_key}")
    
    def __contains__(self, key):
        return key in self._cache
    
    def __len__(self):
        return len(self._cache)
    
    def items(self):
        return self._cache.items()
    
    def keys(self):
        return self._cache.keys()
    
    def values(self):
        return self._cache.values()
    
    def clear(self):
        """Limpia todo el cache."""
        self._cache.clear()
    
    def pop(self, key, default=None):
        """Elimina y retorna una entrada."""
        return self._cache.pop(key, default)


class TTLSet:
    """
    Set con tiempo de vida (TTL) automático.
    Las entradas expiran después de un tiempo determinado.
    """
    
    def __init__(self, ttl_seconds: int = 86400):
        """
        Args:
            ttl_seconds: Tiempo de vida en segundos (default: 24 horas)
        """
        self.ttl = ttl_seconds
        self._data = {}  # {key: expiry_timestamp}
        self._last_cleanup = time.time()
    
    def add(self, key):
        """Agrega una clave con expiración."""
        now = time.time()
        self._data[key] = now + self.ttl
        
        # Cleanup periódico (cada 100 adds)
        if now - self._last_cleanup > 60:  # Cada minuto
            self._cleanup()
    
    def __contains__(self, key):
        """Verifica si clave existe y no ha expirado."""
        if key not in self._data:
            return False
        
        if time.time() > self._data[key]:
            del self._data[key]
            return False
        
        return True
    
    def discard(self, key):
        """Elimina clave si existe."""
        self._data.pop(key, None)
    
    def remove(self, key):
        """Elimina clave, lanza error si no existe."""
        if key not in self._data:
            raise KeyError(key)
        del self._data[key]
    
    def _cleanup(self):
        """Elimina entradas expiradas."""
        now = time.time()
        expired = [k for k, expiry in self._data.items() if now > expiry]
        for key in expired:
            del self._data[key]
        
        self._last_cleanup = now
        if expired:
            log.debug(f"TTL cleanup: removed {len(expired)} expired entries")
    
    def __len__(self):
        """Retorna cantidad de entradas válidas."""
        self._cleanup()
        return len(self._data)
    
    def clear(self):
        """Limpia todo el set."""
        self._data.clear()


class PersistentLRUCache(LRUCache):
    """
    LRU Cache que puede persistirse a MongoDB.
    """
    
    def __init__(self, max_size: int = 1000, collection=None, name: str = "cache"):
        super().__init__(max_size)
        self.collection = collection
        self.name = name
        self._last_save = time.time()
    
    async def load_from_db(self):
        """Carga datos desde MongoDB."""
        if not self.collection:
            return
        
        try:
            docs = await asyncio.get_event_loop().run_in_executor(
                None,
                lambda: list(self.collection.find({"cache_name": self.name}).limit(self.max_size))
            )
            
            for doc in docs:
                key = doc.get("key")
                value = doc.get("value")
                if key:
                    self._cache[key] = value
            
            log.info(f"Loaded {len(self._cache)} entries from DB for {self.name}")
            
        except Exception as e:
            log.error(f"Error loading cache from DB: {e}")
    
    async def save_to_db(self):
        """Guarda datos a MongoDB."""
        if not self.collection:
            return
        
        try:
            # Limpiar cache anterior
            await asyncio.get_event_loop().run_in_executor(
                None,
                lambda: self.collection.delete_many({"cache_name": self.name})
            )
            
            # Insertar datos actuales
            docs = [
                {"cache_name": self.name, "key": k, "value": v, "updated_at": time.time()}
                for k, v in self._cache.items()
            ]
            
            if docs:
                await asyncio.get_event_loop().run_in_executor(
                    None,
                    lambda: self.collection.insert_many(docs)
                )
            
            self._last_save = time.time()
            log.info(f"Saved {len(docs)} entries to DB for {self.name}")
            
        except Exception as e:
            log.error(f"Error saving cache to DB: {e}")
    
    async def auto_save(self, interval_seconds: int = 300):
        """Guarda automáticamente cada X segundos."""
        while True:
            await asyncio.sleep(interval_seconds)
            await self.save_to_db()


# Instancias globales recomendadas
mining_stats = LRUCache(max_size=1000)
processed_txs = TTLSet(ttl_seconds=86400)  # 24 horas
