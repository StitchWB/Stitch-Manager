import { describe, it, expect, jest, beforeEach } from '@jest/globals';
import { render, screen, waitFor } from '@testing-library/react';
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

  it('keeps a visible star on every provider row', async () => {
    const user = userEvent.setup();
    const providers = [
      mkProvider('kiro', 'Kiro'),
      mkProvider('aws', 'AWS'),
      mkProvider('openai', 'OpenAI'),
    ];
    render(
      <ProviderSelector
        activeProvider="kiro"
        onProviderChange={jest.fn()}
        providers={providers}
      />,
    );

    await openPalette(user);

    const rows = screen.getAllByRole('option');
    expect(rows).toHaveLength(3);
    for (const row of rows) {
      const star = row.querySelector('button[aria-label*="favorites"]') as HTMLElement | null;
      expect(star).toBeTruthy();
      expect(star?.className).not.toContain('opacity-0');
      expect(star?.className).toContain('text-slate-600');
    }
  });

  it('renders the empty-favorites explainer row when nothing is pinned', async () => {
    const user = userEvent.setup();
    render(
      <ProviderSelector
        activeProvider="kiro"
        onProviderChange={jest.fn()}
        providers={[mkProvider('kiro', 'Kiro')]}
      />,
    );

    await openPalette(user);

    const favoritesGroup = document.querySelector('[cmdk-group][data-value="favorites"]');
    expect(favoritesGroup).toBeTruthy();
    expect(favoritesGroup?.querySelector('.col-span-2')).toBeTruthy();
    expect(favoritesGroup?.querySelector('[role="option"]')).toBeNull();
  });

  it('renders section counts in the custom group headings', async () => {
    const user = userEvent.setup();
    const providers = [
      mkProvider('kiro', 'Kiro', false, 'ide'),
      mkProvider('cursor', 'Cursor', false, 'ide'),
      mkProvider('openai', 'OpenAI', false, 'ai'),
    ];
    render(
      <ProviderSelector
        activeProvider="kiro"
        onProviderChange={jest.fn()}
        providers={providers}
      />,
    );

    await openPalette(user);

    const headings = Array.from(document.querySelectorAll('[cmdk-group-heading]'));
    const ideHeading = headings.find(heading => heading.textContent?.includes('IDE'));
    const aiHeading = headings.find(heading => heading.textContent?.includes('AI / API'));
    expect(ideHeading?.textContent).toContain('· 2');
    expect(aiHeading?.textContent).toContain('· 1');
  });

  it('toggles the highlighted provider favorite with the F shortcut', async () => {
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
    await waitFor(() => {
      expect(document.querySelector('[cmdk-item][aria-selected="true"]')).toBeTruthy();
    });
    await user.keyboard('f');

    expect(useUIPreferencesStore.getState().providerPicker.favorites).toContain('aws');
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
