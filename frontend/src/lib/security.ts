import { ENTITY_TYPES, type EntityType } from '@/types';

const ENTITY_PATTERN = ENTITY_TYPES.join('|');
const STRICT_PLACEHOLDER_RE = new RegExp(`^\\[(${ENTITY_PATTERN})_([1-9]\\d*)\\]$`);

export function parsePlaceholderToken(
  token: string,
): { readonly entityType: EntityType; readonly index: number } | null {
  const match = STRICT_PLACEHOLDER_RE.exec(token.trim());
  if (!match) {
    return null;
  }
  const entityType = match[1] as EntityType | undefined;
  const indexRaw = match[2];
  if (!entityType || !indexRaw) {
    return null;
  }
  const index = Number.parseInt(indexRaw, 10);
  if (!Number.isSafeInteger(index) || index < 1) {
    return null;
  }
  return { entityType, index };
}

export function isPlaceholderToken(token: string): boolean {
  return parsePlaceholderToken(token) !== null;
}

export function isLoopbackAddress(address: string): boolean {
  const normalized = address.trim().toLowerCase();
  return (
    normalized.startsWith('127.0.0.1') ||
    normalized.startsWith('localhost') ||
    normalized.startsWith('[::1]') ||
    normalized === '::1'
  );
}
