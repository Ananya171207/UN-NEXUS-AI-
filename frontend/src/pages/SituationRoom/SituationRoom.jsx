
import { useCallback, useMemo, useState } from 'react';
import { Activity, Flame, Globe, MapPin } from 'lucide-react';
import Panel from '../../components/common/Panel';
import MetricCard from '../../components/common/MetricCard';
import saved from '../../data/savedNews.json';
import WorldMap from '../../components/maps/WorldMap';
import useAsync from '../../hooks/useAsync';
import useNow from '../../hooks/useNow';
import {
  getCountries,
  getEvents,
  getCountryProfile,
} from '../../services/situationService';
import { REGION_VIEWS } from '../../data/taxonomy';
import FilterBar from './FilterBar';
import CountryPanel from './CountryPanel';
import EventFeed from './EventFeed';
import RegionalMonitor from './RegionalMonitor';
import Timeline from './Timeline';
import EventModal from './EventModal';
import {
  buildMarkers,
  filterEvents,
  suggestCountries,
  summarizeRegions,
} from './utils';
import './SituationRoom.css';

const NONE = [];

export default function SituationRoom() {
  const countriesQuery = useAsync(getCountries);
  const eventsQuery = useAsync(getEvents);
  const now = useNow(60000).getTime();

  const [region, setRegion] = useState('All');
  const [categories, setCategories] = useState(NONE);
  const [minSeverity, setMinSeverity] = useState('low');
  const [selectedId, setSelectedId] = useState(null);
  const [onlySelected, setOnlySelected] = useState(false);
  const [openEvent, setOpenEvent] = useState(null);

  const countries = countriesQuery.data?.length ? countriesQuery.data : saved.countries;
  const [archive, setArchive] = useState(false);
  const events = !archive && eventsQuery.data?.length ? eventsQuery.data : saved.events;
  const isSaved = events[0].source === 'Saved UN News';
  const feedMessage = archive ? 'Saved articles selected' : eventsQuery.loading ? 'Checking live feeds…'
    : eventsQuery.error ? 'News API unavailable' : !eventsQuery.data?.length ? 'No articles returned by the server'
    : isSaved ? 'Live feeds unavailable' : [...new Set(events.map(e => e.source))].join(' + ');

  const countriesById = useMemo(
    () => Object.fromEntries(countries.map((c) => [c.id, c])),
    [countries]
  );

  // Events under category + severity filters, across every region.
  const eventsAllRegions = useMemo(
    () => filterEvents(events, countriesById, {
      region: 'All',
      categories,
      minSeverity,
    }),
    [events, countriesById, categories, minSeverity]
  );

  const filteredEvents = useMemo(
    () =>
      region === 'All'
        ? eventsAllRegions
        : eventsAllRegions.filter(
            (e) => countriesById[e.countryId]?.region === region
          ),
    [eventsAllRegions, region, countriesById]
  );

  const visibleCountries = useMemo(
    () =>
      region === 'All'
        ? countries
        : countries.filter((c) => c.region === region),
    [countries, region]
  );

  const markers = useMemo(
    () => buildMarkers(visibleCountries, filteredEvents),
    [visibleCountries, filteredEvents]
  );

  const regionSummaries = useMemo(
    () => summarizeRegions(countries, eventsAllRegions, countriesById),
    [countries, eventsAllRegions, countriesById]
  );

  const suggestions = useMemo(
    () => suggestCountries(countries, events),
    [countries, events]
  );

  const selected = selectedId ? countriesById[selectedId] || null : null;
  const selectedCountryCode = selected?.code || selected?.id || null;

  const loadProfile = useCallback(({signal}) => selectedCountryCode
    ? getCountryProfile(selectedCountryCode, signal) : null, [selectedCountryCode]);
  const {data: profile, loading: profileLoading, error: profileError} = useAsync(loadProfile);

  const selectedEvents = useMemo(
    () =>
      selected
        ? events
            .filter((e) => e.countryId === selected.id)
            .sort(
              (a, b) =>
                new Date(b.occurredAt) - new Date(a.occurredAt)
            )
        : NONE,
    [events, selected]
  );

  const feedEvents =
    onlySelected && selected
      ? filteredEvents.filter((e) => e.countryId === selected.id)
      : filteredEvents;

  function showEvent(id) {
    setOpenEvent(events.find(e => e.id === id) || null);
  }

  const view = selected?.position
    ? { center: selected.position, zoom: 4 }
    : REGION_VIEWS[region];

  const activeFilters =
    (onlySelected && selected ? 1 : 0) + (region !== 'All' ? 1 : 0) +
    categories.length +
    (minSeverity !== 'low' ? 1 : 0);

  const urgentCount = feedEvents.filter(
    (e) => e.severity === 'high' || e.severity === 'critical'
  ).length;

  const regionsWithEvents = new Set(
    feedEvents
      .map((e) => countriesById[e.countryId]?.region)
      .filter(Boolean)
  ).size;

  const pickCountry = useCallback(
    (id) => {
      const country = countriesById[id];
      setSelectedId(id);

      // Make sure the chosen country is not hidden by the region filter.
      setRegion((r) =>
        r !== 'All' && country && country.region !== r ? 'All' : r
      );
    },
    [countriesById]
  );

  const handleMapSelect = useCallback(
    (id) => (id ? pickCountry(id) : setSelectedId(null)),
    [pickCountry]
  );

  function changeRegion(next) {
    setRegion(next);

    if (next !== 'All' && selected && selected.region !== next) {
      setSelectedId(null);
      setOnlySelected(false);
    }
  }

  function toggleCategory(id) {
    setCategories((list) =>
      list.includes(id)
        ? list.filter((c) => c !== id)
        : [...list, id]
    );
  }

  function resetFilters() {
    setOnlySelected(false);
    setRegion('All');
    setCategories(NONE);
    setMinSeverity('low');
  }

  function clearSelection() {
    setSelectedId(null);
    setOnlySelected(false);
  }

  const closeModal = useCallback(
    () => setOpenEvent(null),
    []
  );

  return (
    <div className="page situation">
      <header className="page-header reveal">
        <div>
          <div className="eyebrow">Module 1 · Monitoring · v1.4</div>
          <h1>Global Situation Room</h1>
          <p>
            Monitor countries, regions and events. Select a pin to open a country brief.
          </p>
        </div>
      </header>

      <div className="feed-state" role="status">
        <span>
          <strong>{events.length} {isSaved ? 'saved headlines' : 'articles'}</strong>
          {isSaved && ' · UN News through ' + events[0].occurredAt.slice(0, 10)}
          {' · '}{feedMessage}
        </span>
        <div className="news-controls">
          <button type="button" className="btn" onClick={() => {
            resetFilters();
            document.querySelector('.sr-middle')?.scrollIntoView({behavior:'smooth'});
          }}>View all {events.length} articles</button>
          <button type="button" className="btn" aria-pressed={archive}
            onClick={() => { setArchive(v => !v); resetFilters(); }}>
            {archive ? 'Use automatic feed' : 'Saved headlines'}
          </button>
          <button type="button" className="btn" onClick={() => {
            setArchive(false); resetFilters(); eventsQuery.reload();
          }} disabled={eventsQuery.loading}>Refresh events</button>
        </div>
      </div>
      <FilterBar
        countries={countries}
        onPickCountry={pickCountry}
        region={region}
        onRegion={changeRegion}
        categories={categories}
        onToggleCategory={toggleCategory}
        minSeverity={minSeverity}
        onMinSeverity={setMinSeverity}
        activeFilters={activeFilters}
        onReset={resetFilters}
      />

      <section className="sr-stats" aria-label="Summary">
        <MetricCard
          index={2}
          label="Countries in view"
          value={visibleCountries.length}
          note={`of ${countries.length} available`}
          icon={Globe}
        />
        <MetricCard
          index={3}
          label="Events shown"
          value={String(feedEvents.length)}
          note="after filters"
          icon={Activity}
        />
        <MetricCard
          index={4}
          label="High and critical"
          value={urgentCount}
          note="needing attention"
          icon={Flame}
        />
        <MetricCard
          index={5}
          label="Regions with events"
          value={regionsWithEvents}
          note="of 6 regions"
          icon={MapPin}
        />
      </section>

      <section className="sr-top">
        <Panel
          title="World map"
          subtitle={
            selected
              ? `Focused on ${selected.name}`
              : region === 'All'
                ? 'Global view'
                : region
          }
          className="sr-map-panel"
          index={6}
          flush
        >
          <div className="sr-map-frame">
            <WorldMap
              markers={markers}
              selectedId={selectedId}
              onSelect={handleMapSelect}
              view={view}
            />
          </div>
        </Panel>

        <CountryPanel
          key={selected ? selected.id : 'none'}
          country={selected}
          profile={profile}
          profileLoading={profileLoading}
          profileError={profileError?.message}
          events={selectedEvents}
          suggestions={suggestions}
          onPickCountry={pickCountry}
          onClear={clearSelection}
          onOpenEvent={showEvent}
          now={now}
        />
      </section>

      <section className="sr-middle">
        <EventFeed
          events={feedEvents}
          countriesById={countriesById}
          selectedCountry={selected}
          onlySelected={onlySelected}
          onToggleOnlySelected={() => setOnlySelected((v) => !v)}
          onOpen={showEvent}
          onReset={resetFilters}
          now={now}
        />
        <RegionalMonitor
          summaries={regionSummaries}
          activeRegion={region}
          onSelectRegion={changeRegion}
        />
      </section>

      <Timeline
        events={feedEvents}
        countriesById={countriesById}
        onOpen={showEvent}
        now={now}
      />

      {openEvent && (
        <EventModal
          event={openEvent}
          country={countriesById[openEvent.countryId]}
          now={now}
          onClose={closeModal}
          onViewCountry={(id) => {
            pickCountry(id);
            closeModal();
          }}
        />
      )}
    </div>
  );
}
