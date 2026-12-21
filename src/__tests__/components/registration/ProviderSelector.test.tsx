import { describe, it, expect, jest, beforeEach } from '@jest/globals';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { ProviderSelector } from '../../../components/registration/ProviderSelector';
import { useUIPreferencesStore } from '../../../stores/uiPreferences';
import type { ProviderInfo } from '../../../lib/backend';

const mkProvider = (
  id: string,
  displayName: string,
  requiresMachineId = false,
  category?: string,
): ProviderInfo => ({ id, displayName, requiresMachineId, category });

const openPalette = async (user: ReturnType<typeof userEvent.setup>) => {
  await user.click(screen.getByRole('button', { name: /provider|провайдер/i }));
};

describe('ProviderSelector', () => {
  beforeEach(() => {
    localStorage.clear();
    useUIPreferencesStore.setState({
      providerPicker: { favorites: [], recents: [] },
    });
  });

  it('shows active provider displayName in collapsed trigger', () => {
    const providers = [mkProvider('kiro_v2', 'Kiro v2', true)];
    render(
      <ProviderSelector
        activeProvider="kiro_v2"
        onProviderChange={jest.fn()}
        providers={providers}
      />,
    );

    expect(screen.getByText('Kiro v2')).toBeTruthy();
  });

  it('shows requiresMachineId badge for providers that require it', async () => {
    const user = userEvent.setup();
    const providers = [
      mkProvider('kiro_v2', 'Kiro v2', true),
      mkProvider('aws', 'AWS', false),
    ];
    render(
      <ProviderSelector
        activeProvider="kiro_v2"
        onProviderChange={jest.fn()}
        providers={providers}
      />,
    );

    // Active provider with requiresMachineId shows the badge in the trigger.
    expect(screen.getByText('Machine ID')).toBeTruthy();

    await openPalette(user);

    expect(screen.getAllByText('Kiro v2').length).toBeGreaterThanOrEqual(1);
    expect(screen.getByText('AWS')).toBeTruthy();
  });

  it('renders all provider displayNames when the palette is open', async () => {
    const user = userEvent.setup();
    const providers = [
      mkProvider('kiro_v2', 'Kiro v2'),
      mkProvider('aws', 'AWS'),
      mkProvider('openai', 'OpenAI'),
    ];
    render(
      <ProviderSelector
        activeProvider="kiro_v2"
        onProviderChange={jest.fn()}
        providers={providers}
      />,
    );

    await openPalette(user);

    expect(screen.getAllByText('Kiro v2').length).toBeGreaterThanOrEqual(1);
    expect(screen.getByText('AWS')).toBeTruthy();
    expect(screen.getByText('OpenAI')).toBeTruthy();
  });

  it('calls onProviderChange when a provider is selected', async () => {
    const user = userEvent.setup();
    const onProviderChange = jest.fn();
    const providers = [
      mkProvider('kiro_v2', 'Kiro v2'),
      mkProvider('aws', 'AWS'),
    ];
    render(
      <ProviderSelector
        activeProvider="kiro_v2"
        onProviderChange={onProviderChange}
        providers={providers}
      />,
    );

    await openPalette(user);
    await user.click(screen.getByText('AWS'));

    expect(onProviderChange).toHaveBeenCalledWith('aws');
  });

  it('filters providers by search query', async () => {
    const user = userEvent.setup();
    const providers = [
      mkProvider('kiro_v2', 'Kiro v2'),
      mkProvider('aws', 'AWS'),
      mkProvider('openai', 'OpenAI'),
    ];
    render(
      <ProviderSelector
        activeProvider="kiro_v2"
        onProviderChange={jest.fn()}
        providers={providers}
      />,
    );

    await openPalette(user);
    await user.type(screen.getByPlaceholderText(/search providers/i), 'openai');

    expect(screen.getByText('OpenAI')).toBeTruthy();
    expect(screen.queryByText('AWS')).toBeNull();
  });

  it('groups providers by category when categories are present', async () => {
    const user = userEvent.setup();
    const providers = [
      mkProvider('kiro', 'Kiro', false, 'ide'),
      mkProvider('openai', 'OpenAI', false, 'ai'),
      mkProvider('github', 'GitHub', false, 'git'),
    ];
    render(
      <ProviderSelector
        activeProvider="kiro"
        onProviderChange={jest.fn()}
        providers={providers}
      />,
    );

    await openPalette(user);

    expect(screen.getByText('IDE')).toBeTruthy();
    expect(screen.getByText('AI / API')).toBeTruthy();
    expect(screen.getByText('Git')).toBeTruthy();
  });

  it('toggles favorites without selecting the provider', async () => {
    const user = userEvent.setup();
    const onProviderChange = jest.fn();
    const providers = [
      mkProvider('kiro', 'Kiro'),
      mkProvider('aws', 'AWS'),
    ];
    render(
      <ProviderSelector
        activeProvider="kiro"
        onProviderChange={onProviderChange}
        providers={providers}
      />,
    );

    await openPalette(user);
    // Rows are sorted alphabetically: AWS renders before Kiro, so target the
    // star inside the Kiro row explicitly rather than relying on DOM order.
    // The trigger also renders the active provider name, so match the cmdk
    // option row (role="option") rather than bare text.
    const kiroRow = screen
      .getAllByRole('option')
      .find(row => row.textContent?.includes('Kiro')) as HTMLElement;
    const star = kiroRow.querySelector('button[aria-label*="favorites"]') as HTMLElement;
    await user.click(star);

    // Star click must not select the provider.
    expect(onProviderChange).not.toHaveBeenCalled();
    expect(useUIPreferencesStore.getState().providerPicker.favorites).toContain('kiro');

    // Favorites section now renders with its heading.
    expect(screen.getByText('Favorites')).toBeTruthy();
  });

  it('records selection in recents and shows the recent section', async () => {
    const user = userEvent.setup();
    const providers = [
      mkProvider('kiro', 'Kiro'),
      mkProvider('aws', 'AWS'),
    ];
    render(
      <ProviderSelector
        activeProvider="kiro"
        onProviderChange={jest.fn()}
        providers={providers}
      />,
    );

    await openPalette(user);
    await user.click(screen.getByText('AWS'));

    expect(useUIPreferencesStore.getState().providerPicker.recents[0]).toBe('aws');

    // Reopen: the Recent section lists the freshly used provider.
    await openPalette(user);
    expect(screen.getByText('Recent')).toBeTruthy();
  });
});
