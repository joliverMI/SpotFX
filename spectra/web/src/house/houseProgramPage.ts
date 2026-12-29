/** Where the house program's own page is, for a link or the House chip's
 * tap. The program serves it at its root, its tabs as hashes (`#switch`
 * is the switch between the two systems). With no address set, it is on
 * the computer the app is served from, at the program's port. */
import type { HouseProgram } from './types';

export type HousePageTab = 'switch';

export function housePageUrl(
  program: Pick<HouseProgram, 'page_url' | 'port'> | undefined,
  tab?: HousePageTab,
  where: Pick<Location, 'protocol' | 'hostname'> = window.location,
): string | null {
  if (!program) return null;
  const hash = tab ? `#${tab}` : '';
  if (program.page_url) return program.page_url.replace(/#.*$/, '') + hash;
  if (!program.port) return null;
  const host = where.hostname.includes(':') ? `[${where.hostname}]` : where.hostname;
  return `${where.protocol}//${host}:${program.port}/${hash}`;
}
