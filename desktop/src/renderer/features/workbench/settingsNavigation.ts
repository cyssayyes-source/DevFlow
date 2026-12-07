import type { SettingsSection } from './types';

export const SETTINGS_SECTIONS: SettingsSection[] = ['general', 'providers', 'tools', 'terminal', 'memory'];

export const SETTINGS_NAVIGATION_EVENT = 'devflow:settings-navigation';

function navigate(hash: string) {
  if (window.location.hash === hash || window.location.hash === `#${hash}`) return true;
  const event = new CustomEvent(SETTINGS_NAVIGATION_EVENT, { cancelable: true, detail: { hash } });
  const allowed = window.dispatchEvent(event);
  if (allowed) window.location.hash = hash;
  return allowed;
}

export function readSettingsSection(): SettingsSection | null {
  const route = window.location.hash.slice(1).split('/');
  if (route[1] !== 'settings') return null;
  return SETTINGS_SECTIONS.includes(route[2] as SettingsSection) ? route[2] as SettingsSection : 'general';
}

export function navigateSettings(section: SettingsSection) {
  return navigate(`/settings/${section}`);
}

export function navigateWorkbench() {
  return navigate('');
}
