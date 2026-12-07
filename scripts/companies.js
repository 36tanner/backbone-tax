// Company RSU pages (/rsu/<slug>). Vesting descriptions are hedged on purpose: schedules vary by grant
// and change over time, so every page sends readers to their own equity portal for the real dates.
const COMPANIES = [
  { slug: 'amazon', name: 'Amazon', state: 'none', stateNote: 'Seattle-area employees pay no state income tax on vests: Washington doesn\'t tax wages, and its capital gains tax doesn\'t apply to RSU income.',
    schedule: 'Amazon grants are commonly reported as back-loaded: about 5% after the first year, 15% in the second, then roughly 20% every six months in years three and four. Cash sign-on bonuses usually fill the early years.',
    angle: 'Because the big vests land in years three and four, the tax gap shows up late. Many people owe for the first time in their third year.' },
  { slug: 'google', name: 'Google (Alphabet)', state: 'CA', stateNote: 'In California, vests are withheld at 10.23% state, close to the top rates most Googlers pay, so the gap is mostly federal.',
    schedule: 'Recent Alphabet grants are commonly reported to vest monthly or quarterly over four years, often front-loaded and often without a one-year cliff.',
    angle: 'Frequent vests mean the shortfall builds quietly all year instead of arriving in one obvious lump.' },
  { slug: 'meta', name: 'Meta', state: 'CA', stateNote: 'In California, state withholding on vests is 10.23%, which roughly matches the 9.3%–11.3% brackets most employees fall in.',
    schedule: 'Meta grants are commonly reported to vest quarterly over four years, with refresher grants added each year that stack on top.',
    angle: 'Refreshers stack, so total vest income often climbs year over year while withholding stays at a flat 22%.' },
  { slug: 'microsoft', name: 'Microsoft', state: 'none', stateNote: 'Redmond-area employees pay no state income tax on vests, so the only gap is federal.',
    schedule: 'Microsoft stock awards are commonly reported to vest quarterly or semi-annually over four or five years, depending on the grant, with annual stock awards on top.',
    angle: 'With no state tax, the whole gap is the difference between 22% and your federal bracket, and it\'s easy to underestimate.' },
  { slug: 'apple', name: 'Apple', state: 'CA', stateNote: 'In California, vests are withheld at 10.23% state, which roughly matches most employees\' rates.',
    schedule: 'Apple RSUs are commonly reported to vest semi-annually over four years, with refresher grants adding new tranches.',
    angle: 'Semi-annual vests are large and lumpy, so a single vest can push you a bracket higher.' },
  { slug: 'nvidia', name: 'Nvidia', state: 'CA', stateNote: 'In California, vests are withheld at 10.23% state. Share price growth has pushed many employees into the 11.3%–13.3% range, where that falls short too.',
    schedule: 'Nvidia RSUs are commonly reported to vest quarterly over four years, with some grants front-loaded.',
    angle: 'When the share price runs up, vests are worth far more than the grant suggested, and so is the tax gap. Supplemental wages over $1M are withheld at 37%, but anything below that is still 22%.' },
];
module.exports = { COMPANIES };
