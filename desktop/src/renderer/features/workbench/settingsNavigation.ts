import type { SettingsSection } from './types';

export const SETTINGS_SECTIONS: SettingsSection[] = ['general', 'providers', 'tools', 'terminal', 'memory'];

export function readSettingsSection(): SettingsSection | null {
  const route = window.location.hash.slice(1).split('/');
  if (route[1] !== 'settings') return null;
  return SETTINGS_SECTIONS.includes(route[2] as SettingsSection) ? route[2] as SettingsSection : 'general';
}

export function navigateSettings(section: SettingsSection) {
  window.location.hash = `/settings/${section}`;
}

export function navigateWorkbench() {
  window.location.hash = '';
}
