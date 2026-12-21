import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { NetworkCard, type NetworkConfig } from '../../../components/ui/NetworkCard';

const baseConfig: NetworkConfig = {
  enabled: true,
  url: '',
  type: 'http',
  list: '',
  rotationEnabled: false,
};

describe('NetworkCard rotation proxy list', () => {
  it('summarizes config.list rather than the single-proxy url field', () => {
    render(
      <MemoryRouter>
        <NetworkCard
          config={{
            ...baseConfig,
            rotationEnabled: true,
            url: '1|should-not-be-counted',
            list: '1|first\n0|disabled\n1|second',
          }}
          onChange={() => undefined}
        />
      </MemoryRouter>,
    );

    expect(screen.getAllByText(/List: 2 of 3 enabled/).length).toBeGreaterThan(0);
    expect(screen.queryByText(/1 of 1 enabled/)).toBeNull();
  });
});
