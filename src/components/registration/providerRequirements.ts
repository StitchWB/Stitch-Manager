import type { ProviderName } from '../../types/ui';

export interface ProviderRequirementHint {
  title: string;
  points: string[];
}

export const PROVIDER_REQUIREMENT_HINTS: Partial<Record<ProviderName, ProviderRequirementHint>> = {
  openai: {
    title: 'autoReg.providerRequirements.openaiTitle',
    points: [
      'autoReg.providerRequirements.openaiPoint1',
      'autoReg.providerRequirements.openaiPoint2',
      'autoReg.providerRequirements.openaiPoint3',
    ],
  },
  aws: {
    title: 'autoReg.providerRequirements.awsTitle',
    points: ['autoReg.providerRequirements.awsPoint1'],
  },
};
