// The Orbee documentation: https://tosun-si.github.io/orbee
import { defineConfig } from 'astro/config';
import starlight from '@astrojs/starlight';

export default defineConfig({
  site: 'https://tosun-si.github.io',
  base: '/orbee',
  integrations: [
    starlight({
      title: 'Orbee',
      logo: { light: './src/assets/orbee.svg', dark: './src/assets/orbee-dark.svg' },
      favicon: '/favicon.svg',
      customCss: ['./src/styles/theme.css'],
      // the card shown when a docs link is shared (Slack, LinkedIn, X...)
      head: [
        // PNG fallbacks: browsers without SVG favicons, and the iOS home screen icon
        { tag: 'link', attrs: { rel: 'icon', type: 'image/png', sizes: '32x32', href: '/orbee/favicon-32.png' } },
        { tag: 'link', attrs: { rel: 'apple-touch-icon', href: '/orbee/apple-touch-icon.png' } },
        { tag: 'meta', attrs: { property: 'og:image', content: 'https://tosun-si.github.io/orbee/og.png' } },
        { tag: 'meta', attrs: { name: 'twitter:card', content: 'summary_large_image' } },
      ],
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
            'guides/morning-brief',
            'guides/incidents',
            'guides/what-failed',
            'guides/what-changed',
            'guides/who-has-access',
            'guides/bigquery-costs',
            'guides/waste',
            'guides/coverage',
          ],
        },
        {
          label: 'With an AI agent',
          items: ['agents/claude-code-plugin', 'agents/antigravity-plugin', 'agents/mcp-server', 'agents/skill'],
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
