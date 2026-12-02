// The Orbee documentation: https://tosun-si.github.io/orbee
import { defineConfig } from 'astro/config';
import starlight from '@astrojs/starlight';

export default defineConfig({
  site: 'https://tosun-si.github.io',
  base: '/orbee',
  integrations: [
    starlight({
      title: 'Orbee',
      description:
        'Understand your Google Cloud platform across projects: what changed, what failed, who has access. Read-only, for people and AI agents.',
      social: [{ icon: 'github', label: 'GitHub', href: 'https://github.com/tosun-si/orbee' }],
      editLink: { baseUrl: 'https://github.com/tosun-si/orbee/edit/main/website/' },
      lastUpdated: true,
      sidebar: [
        {
          label: 'Start here',
          items: ['start/introduction', 'start/installation', 'start/permissions'],
        },
        {
          label: 'Guides',
          items: [
            'guides/incidents',
            'guides/what-failed',
            'guides/what-changed',
            'guides/who-has-access',
            'guides/coverage',
          ],
        },
        {
          label: 'With an AI agent',
          items: ['agents/claude-code-plugin', 'agents/mcp-server', 'agents/skill'],
        },
        {
          label: 'Reference',
          items: [
            'reference/answer-contract',
            'reference/cli',
            'reference/mcp-tools',
            'reference/configuration',
            'reference/bigquery-source',
          ],
        },
      ],
    }),
  ],
});
