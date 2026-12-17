require('dotenv').config();

function parseSchemas() {
  const raw = process.env.SCHEMAS || '';
  if (!raw) {
    return [
      { name: 'temple.keys', category: 'keys' },
      { name: '__all__', category: 'general' },
    ];
  }
  return raw.split('|').map(item => {
    const [name, category] = item.split(':');
    return { name: name.trim(), category: category.trim() };
  });
}

module.exports = {
  get WEBHOOK_URL() { return process.env.WEBHOOK_URL || ''; },
  get WEBHOOK_KEYS_URL() { return process.env.WEBHOOK_KEYS_URL || ''; },
  get WEBHOOK_DROPS_URL() { return process.env.WEBHOOK_DROPS_URL || ''; },
  get WEBHOOK_LAND_URL() { return process.env.WEBHOOK_LAND_URL || ''; },
  get WEBHOOK_BUILDING_URL() { return process.env.WEBHOOK_BUILDING_URL || ''; },
  get WEBHOOK_WORKERS_URL() { return process.env.WEBHOOK_WORKERS_URL || ''; },
  get CHECK_INTERVAL_MS() { return parseInt(process.env.CHECK_INTERVAL_MS) || 120000; },
  get DROPS_CHECK_INTERVAL_MS() { return parseInt(process.env.DROPS_CHECK_INTERVAL_MS) || 120000; },
  get SCHEMAS() { return parseSchemas(); },
  // AtomicHub drops (https://wax.atomichub.io/drops/<id>) whose sales are posted to WEBHOOK_URL
  get ATOMICHUB_DROP_IDS() {
    return (process.env.ATOMICHUB_DROP_IDS ?? '92682,92683').split(',').map(id => id.trim()).filter(Boolean);
  },
  // Account that receives the payment of those drops (their price_recipient)
  get ATOMICHUB_DROP_RECIPIENT() { return process.env.ATOMICHUB_DROP_RECIPIENT || 'novolitegame'; },
};
