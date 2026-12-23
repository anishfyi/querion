// Addresses from before 1.0, and guesses people make. Each goes to the page that has the answer now.
const now = {architecture: 'safety', 'cli-and-api': 'command-line', cli: 'command-line', api: 'command-line', mcp: 'command-line', configuration: 'settings', config: 'settings', 'data-sources': 'sources', databases: 'sources',
  examples: 'first-question', 'how-it-works': 'first-question', quickstart: 'first-question', install: 'installation', 'safety-model': 'safety', security: 'safety', privacy: 'safety', status: 'test-results', evals: 'test-results', results: 'test-results',
  troubleshooting: '', faq: 'questions', docker: 'server', deploy: 'server', 'power-bi': 'outputs', powerbi: 'outputs', slides: 'outputs', excel: 'outputs', charts: 'outputs', dashboards: 'outputs', alerts: 'schedules', roles: 'people',
  metrics: 'words', 'microsoft-teams': 'teams', chert: 'facetime', call: 'facetime', calls: 'facetime'};
const name = location.pathname.toLowerCase().replace(/^\/(docs\/)?|\/$|\.html?$|\.md$/g, ''), known = document.querySelector('main').dataset.pages.split(' ');
const to = name in now ? now[name] : known.includes(name) ? name : null;
if (to !== null && (to === '' || known.includes(to)) && location.pathname !== `/docs/${to}/`) location.replace(`/docs/${to && to + '/'}`);
