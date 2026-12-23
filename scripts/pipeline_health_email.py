#!/usr/bin/env python3
"""Read-only pipeline health digest; SMTP sending is optional."""
import argparse
from urllib.error import HTTPError
import csv
import io
from collections import Counter, defaultdict
import base64
from http.client import HTTPException
from urllib.parse import quote
from urllib.request import Request, urlopen
import html
import json
import os
import re
import smtplib
import ssl
import unicodedata
from datetime import datetime, timezone, timedelta
from email.message import EmailMessage
from email.utils import formataddr, getaddresses
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml

ROOT = Path(__file__).resolve().parents[1]
BAD = re.compile(r'\b(?:FAIL(?:ED|URE)?|ERROR|FATAL)\b', re.I)
WARN = re.compile(r'\bWARN(?:ING)?\b', re.I)
SUCCESS = re.compile(r'\bSUCCESS\b', re.I)


def fmt(x):
    return str(x).replace('_', ' ').strip().title()


def parse_dt(value):
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace('Z', '+00:00')).replace(tzinfo=timezone.utc) if datetime.fromisoformat(str(value).replace('Z', '+00:00')).tzinfo is None else datetime.fromisoformat(str(value).replace('Z', '+00:00')).astimezone(timezone.utc)
    except (TypeError, ValueError):
        return None


def uniq(items):
    seen, out = set(), []
    for item in items:
        s = str(item).strip()
        if s and s not in seen:
            seen.add(s)
            out.append(s)
    return out


def stages_of(doc):
    stages = list(doc.get('stage_status') or [])
    if not stages:
        for workflow in (doc.get('workflows') or {}).values():
            stages.extend(workflow.get('stages') or [])
    return stages


def status_of(doc):
    """Do not conflate health=healthy with confirmed workflow success."""
    workflows = [doc['workflow']] if isinstance(doc.get('workflow'), dict) else []
    workflows += [v for v in (doc.get('workflows') or {}).values() if isinstance(v, dict)]
    workflow_statuses = [str(w.get('status', '')).lower() for w in workflows if w.get('status')]
    if any(x in ('failure', 'failed', 'error', 'cancelled', 'timed_out') for x in workflow_statuses):
        return 'Failed', 'bad'
    if doc.get('fatal_errors'):
        return 'Failed (fatal errors)', 'bad'
    stage_failures = [s for s in stages_of(doc) if BAD.search(str(s.get('status', ''))) or int(s.get('error_count') or 0) > 0]
    if stage_failures:
        return 'Failed steps reported', 'bad'
    if str(doc.get('status', '')).lower() in ('failed', 'failure', 'error', 'fatal'):
        return 'Pipeline Failed', 'bad'
    if workflow_statuses and all(x in ('success', 'successful', 'completed') for x in workflow_statuses):
        return 'Success', 'good'
    return 'Success not confirmed', 'unknown'


def nonempty(v):
    if isinstance(v, list):
        return len(v)
    if isinstance(v, bool):
        return int(v)
    if isinstance(v, (int, float)):
        return v
    return 0


def gather(doc, cfg, now):
    include = cfg['report']['include']
    sections = {k: [] for k in ('Warnings', 'Fatal errors / failed steps', 'Missing predictions, odds and IDs', 'Game and bet counts', 'Missing output files', 'Model health and validation')}
    add = lambda k, v: sections[k].append(str(v))
    if include.get('warnings'):
        for w in doc.get('warnings') or []:
            add('Warnings', w)
        for league, d in (doc.get('leagues') or {}).items():
            for w in d.get('warnings') or []:
                add('Warnings', w)
        for key in ('sdv_health', 'wnba_bias_drift'):
            for w in (doc.get(key) or {}).get('warnings') or []:
                add('Warnings', w)
    if include.get('fatal_errors'):
        for error in doc.get('fatal_errors') or []:
            add('Fatal errors / failed steps', error)
    if include.get('failed_steps') or include.get('warnings'):
        for stage in stages_of(doc):
            label = stage.get('display_path') or stage.get('name') or stage.get('script') or stage.get('path') or 'Unnamed stage'
            st = str(stage.get('status') or 'Unknown')
            if include.get('failed_steps') and (BAD.search(st) or int(stage.get('error_count') or 0) > 0):
                add('Fatal errors / failed steps', f'{label}: {st} (errors: {stage.get("error_count", 0)})')
            elif include.get('warnings') and (WARN.search(st) or int(stage.get('warning_count') or 0) > 0):
                add('Warnings', f'{label}: {st}')
    if include.get('coverage'):
        for league, d in (doc.get('leagues') or {}).items():
            for group in ('coverage', 'identity'):
                for key, val in (d.get(group) or {}).items():
                    if any(t in key for t in ('missing', 'blank', 'conflict', 'duplicate', 'mismatch', 'not_merged', 'not_scheduled')) and nonempty(val):
                        msg = f'{league.upper()}: {fmt(key)}: {nonempty(val)}'
                        if cfg['report'].get('include_full_game_id_lists') and isinstance(val, list):
                            msg += ' [' + ', '.join(map(str, val)) + ']'
                        add('Missing predictions, odds and IDs', msg)
            for key in ('issues', 'critical_failures'):
                value = d.get(key)
                if isinstance(value, list):
                    for item in value:
                        add('Missing predictions, odds and IDs', f'{league.upper()}: {item}')
                elif isinstance(value, dict):
                    for k, v in value.items():
                        if nonempty(v):
                            add('Missing predictions, odds and IDs', f'{league.upper()}: {fmt(k)}: {nonempty(v)}')
    if include.get('missing_outputs'):
        for stage in stages_of(doc):
            st = str(stage.get('status') or '')
            if stage.get('exists') is False or 'NO OUTPUT' in st.upper():
                add('Missing output files', f'{stage.get("name") or stage.get("script") or stage.get("path") or "Stage"}: {st}; {stage.get("path", "no path")}')
        for name, artifact in (doc.get('artifacts') or {}).items():
            if isinstance(artifact, dict):
                if artifact.get('exists') is False:
                    add('Missing output files', f'{fmt(name)}: {artifact.get("path", "missing")}')
                for f in artifact.get('missing_files') or []:
                    add('Missing output files', f'{fmt(name)}: {f}')
    if include.get('model_health'):
        for key in ('model_health', 'validation', 'report_health', 'sdv_health'):
            d = doc.get(key)
            if not isinstance(d, dict):
                continue
            selected = {k: v for k, v in d.items() if k in ('status', 'checks_failed', 'checks_total', 'failed_reports', 'warning_reports', 'invalid_targets', 'deferred_targets', 'configured_production_source', 'validation_scope')}
            if selected:
                add('Model health and validation', f'{fmt(key)}: ' + '; '.join(f'{fmt(k)}: {", ".join(map(str, v)) if isinstance(v, list) else v}' for k, v in selected.items() if v != []))
        for league, d in (doc.get('leagues') or {}).items():
            if d.get('critical_failures'):
                add('Model health and validation', f'{league.upper()} critical failures: {d["critical_failures"]}')
    return sections


def github_json(repository, endpoint):
    url = f'https://api.github.com/repos/{repository}/{endpoint}'
    req = Request(url, headers={'Accept': 'application/vnd.github+json',
                                'User-Agent': 'bet-tracker-health'})
    if os.getenv('GITHUB_TOKEN'):
        req.add_unredirected_header('Authorization', 'Bearer ' + os.environ['GITHUB_TOKEN'])
    with urlopen(req, timeout=30) as response:
        return json.load(response)


def log_source(spec):
    repository = spec['repository']
    if not re.fullmatch(r'[\w.-]+/[\w.-]+', repository):
        raise ValueError('Expected owner/repository')
    branch = quote(spec.get('branch', 'main'), safe='')
    directory = spec['directory'].strip('/')
    pattern = spec.get('filename_format', '')
    pinned = spec.get('file')
    # Walk directory trees by SHA to avoid the Contents API's 1,000-file limit.
    ref = branch
    for folder in [*directory.split('/'), None]:
        tree = github_json(repository, 'git/trees/' + ref)
        if tree.get('truncated'):
            raise ValueError('Incomplete directory listing')
        entries = tree['tree']
        if folder is not None:
            match = next((e for e in entries if e['type'] == 'tree' and e['path'] == folder), None)
            if not match:
                raise ValueError(f'Log directory missing: {directory}')
            ref = match['sha']
    matches = []
    for item in entries:
        name = item['path']
        if item['type'] != 'blob' or (pinned and name != pinned):
            continue
        try:
            stamp = datetime.strptime(name, pattern)
        except ValueError:
            if not pinned:
                continue
            stamp = None
        matches.append((stamp, name, item))
    if not matches:
        raise ValueError(f'No matching log in {directory}: {pinned or pattern}')
    stamp, name, item = max(matches, key=lambda m: (m[0], m[1]))
    if item.get('size', 0) > 32 * 1024 * 1024:
        raise ValueError(f'{name} exceeds 32 MiB')
    blob = github_json(repository, 'git/blobs/' + item['sha'])
    raw = base64.b64decode(blob['content'])
    encoding = 'utf-16' if raw.startswith((b'\xff\xfe', b'\xfe\xff')) else 'utf-8-sig'
    link = f'https://github.com/{repository}/blob/{branch}/' + quote(directory + '/' + name)
    return name, stamp, link, raw.decode(encoding, errors='replace')


LOG_TIME = re.compile(r'^\[(\d{4}-\d\d-\d\d[ T]\d\d:\d\d:\d\d)\]\s*')


def log_details(spec, report, now, tz):
    name, stamp, link, content = log_source(spec)
    errors, warnings = [], []
    outcome = 'Completion unconfirmed'
    last = validation_time = war_verified = None
    nhl_empty_slate = False
    soccer_fixture_counts = defaultdict(set)
    for line in content.splitlines():
        line = line.strip()
        timestamp = LOG_TIME.match(line)
        if timestamp:
            last = datetime.fromisoformat(timestamp[1])
            line = line[timestamp.end():]
        if line.startswith('START ') and line.endswith('validate_juice_config.py') and last:
            validation_time = last.replace(tzinfo=ZoneInfo(report['log_timezone']))
        if line.startswith('WAR VERIFIED | games='):
            war_verified = line.split('games=')[1].split()[0]
        if line == 'No regular-season/playoff games today. Remaining Stages 00-04 skipped.':
            nhl_empty_slate = True
        fixture = re.fullmatch(r'ESPN FIXTURES \| (\d{4}_\d\d_\d\d) (\w+) \| saved=(\d+)', line)
        if fixture:
            soccer_fixture_counts[fixture[1], fixture[2]].add(int(fixture[3]))
        if 'All official TOI sources failed' in line:
            errors.append(line)
            continue
        end = re.match(r'Finished\. Result:\s*(\w+)', line, re.I)
        if end:
            outcome = end[1].upper()
        elif re.match(r'OK pipeline_health\.py$', line, re.I):
            if outcome == 'Completion unconfirmed':
                outcome = 'Health step completed'
        elif re.search(r'pipeline health:\s*healthy$', line, re.I):
            outcome = 'Health reported healthy'
        if re.match(r'warning: in the working copy of', line, re.I):
            continue
        if re.match(r'(?:STATUS:\s*)?(?:FAIL(?:ED|URE)?|ERROR|FATAL|Traceback|[\w.]+Error)\b', line, re.I) or re.search(r'pipeline health:\s*failed|(?<![\w.])[1-9]\d* errors?\b(?!\s*=)', line, re.I):
            errors.append(line)
        elif re.match(r'(?:STATUS:\s*)?WARN(?:ING)?\b|^SKIP \(earlier failure\)', line, re.I) or re.search(r'(?<![\w.])[1-9]\d* warnings?\b(?!\s*=)|\bWAR TOI FALLBACK\b', line, re.I):
            warnings.append(line)
    when = last or stamp
    if when:
        when = when.replace(tzinfo=ZoneInfo(report['log_timezone']))
        age = (now - when).total_seconds() / 3600
        timing = when.astimezone(tz).strftime('%Y-%m-%d %I:%M %p %Z')
        if age > report['log_freshness_hours'] or age < -0.25:
            timing += ' [STALE]'
    else:
        timing = 'Time unknown [STALE]'
    return dict(name=name, link=link, timing=timing, outcome=outcome,
                when=when, errors=errors, warnings=warnings,
                validation_time=validation_time, war_verified=war_verified,
                nhl_empty_slate=nhl_empty_slate,
                soccer_fixture_counts=soccer_fixture_counts)


FETCH_ERRORS = (OSError, ValueError, KeyError, TypeError, HTTPException, csv.Error)


def source_file(repo, branch, path):
    if not re.fullmatch(r'[\w.-]+/[\w.-]+', repo) or '..' in path.split('/'):
        raise ValueError('Invalid report path')
    data = github_json(repo, 'contents/' + quote(path) + '?ref=' + quote(branch, safe=''))
    if not data.get('content'):
        raise ValueError('Empty or unavailable file')
    return base64.b64decode(data['content']).decode('utf-8-sig')


def prop_report_csv(settings, path, expected, required):
    """Read a reported weekly artifact only when its path matches the expected source."""
    if path != expected:
        raise ValueError('Unexpected prop report artifact path')
    text = read_results_file(settings['reports_repository'], settings['reports_branch'], path)
    return list(result_csv(text, required))


def prop_player_key(record):
    name = unicodedata.normalize('NFKD', record['player_name'])
    name = ''.join(ch for ch in name if not unicodedata.combining(ch))
    return record['espn_player_id'] or re.sub(r'[^a-z0-9]+', '', name.lower())


def prop_selection_day(settings, report, detail, day):
    """Reconcile weekly unmatched counts before reporting just the requested date."""
    data = report['details']
    season, week = count_value(data['season']), count_value(data['week'])
    categories = data['category_stats']
    all_unmatched = []
    for category, stats in categories.items():
        if not re.fullmatch(r'[a-z0-9]+', category):
            raise ValueError('Invalid prop selection category')
        expected = count_value(stats['unmatched'])
        if count_value(stats['matched']) + expected != count_value(stats['output_rows']):
            raise ValueError('Prop selection report counts disagree')
        if not expected:
            continue
        path = (f'docs/win/football/prop_engine/output/{season}/week_{week}_props/'
                f'selections/{category}/week_{week}_props_select.csv')
        records = prop_report_csv(settings, stats['output_file'], path, {
            'game_date', 'game_id', 'player_name', 'espn_player_id',
            'projection_match_status', 'projection_match_method'})
        unmatched = [r for r in records if r['projection_match_status'] == 'unmatched']
        if (len(records) != count_value(stats['output_rows']) or len(unmatched) != expected
                or any(r['projection_match_status'] not in ('matched', 'unmatched') for r in records)):
            raise ValueError('Prop selection CSV and reported counts disagree')
        all_unmatched.extend(unmatched)
    reasons = Counter(r['projection_match_method'] for r in all_unmatched)
    players = {prop_player_key(r) for r in all_unmatched} - {''}
    if (len(all_unmatched) != count_value(detail['unmatched_rows'])
            or len(players) != count_value(detail['unique_unmatched_players'])
            or reasons != Counter(detail['unmatched_failure_reasons'])):
        raise ValueError('Weekly unmatched prop warning and CSVs disagree')
    affected = [r for r in all_unmatched if result_date(r['game_date']) == day]
    if not affected:
        return None
    reasons = Counter(r['projection_match_method'] for r in affected)
    players = {prop_player_key(r) for r in affected} - {''}
    labels = {'espn_id_not_in_player_crosswalk': 'missing ESPN ID mappings',
              'gsis_player_id_not_in_projection_file': 'GSIS IDs missing from projections'}
    msg = f'{day.isoformat()}: {len(affected)} unmatched prop rows across {len(players)} players.'
    if reasons:
        msg += ' ' + ', '.join(f'{n} {labels.get(k, k.replace("_", " "))}' for k, n in reasons.items()) + '.'
    return msg


def prop_organizer_day(settings, report, detail, day):
    """Verify the actual stage-1 output rows rather than inferring them from selection failures."""
    data = report['details']
    season, week = count_value(data['season']), count_value(data['week'])
    base = f'docs/win/football/prop_engine/prop_picks_final/{season}/stage_1/week_{week}'
    columns = {'defense': 'prop_engine_tackles', 'kicking': 'prop_engine_kicking_points',
               'passing': 'prop_engine_passing_yards', 'receiving': 'prop_engine_receiving_yards',
               'rushing': 'prop_engine_rushing_yards'}
    combo_columns = {'pass_rush_yds': 'prop_engine_pr', 'rec_rush_yds': 'prop_engine_rr'}
    outputs = []
    for category, stats in data['simple_outputs'].items():
        outputs.append((stats, f'{base}/{category}/week_{week}_{category}.csv', columns[category]))
    for category, stats in data['combo']['outputs'].items():
        outputs.append((stats, f'{base}/combo/{category}/week_{week}_{category}.csv',
                        combo_columns[category]))
    total_projection = total_id = daily_projection = daily_id = 0
    for stats, path, projection in outputs:
        missing_projection = count_value(stats['missing_engine_projection'])
        missing_id = count_value(stats['missing_engine_player_id'])
        total_projection += missing_projection
        total_id += missing_id
        if not (missing_projection or missing_id):
            continue
        records = prop_report_csv(settings, stats['output_file'], path, {
            'game_date', 'game_id', 'prop_engine_player_id', projection})
        affected_projection = [r for r in records if not r[projection]]
        affected_id = [r for r in records if not r['prop_engine_player_id']]
        if (len(records) != count_value(stats['output_rows'])
                or len(affected_projection) != missing_projection or len(affected_id) != missing_id):
            raise ValueError('Stage-1 prop CSV and report counts disagree')
        daily_projection += sum(result_date(r['game_date']) == day for r in affected_projection)
        daily_id += sum(result_date(r['game_date']) == day for r in affected_id)
    if (total_projection != count_value(detail['missing_engine_projection_rows'])
            or total_id != count_value(detail.get('missing_engine_player_id_rows', 0))):
        raise ValueError('Weekly stage-1 prop warning and CSVs disagree')
    if not (daily_projection or daily_id):
        return None
    parts = []
    if daily_projection:
        parts.append(f'{daily_projection} stage 1 prop rows lacked projections')
    if daily_id:
        parts.append(f'{daily_id} stage 1 prop rows lacked player IDs')
    return f'{day.isoformat()}: ' + '; '.join(parts) + '.'


def stage_messages(doc, settings, row):
    results = {}
    runs = list((doc.get('workflows') or {}).values()) + [doc.get('workflow') or {}]
    ids = {(str(w['run_id']), str(w.get('run_attempt', '1'))) for w in runs if w.get('run_id')}
    for stage in stages_of(doc):
        if not WARN.search(str(stage.get('status'))) and not stage.get('warning_count'):
            continue
        path = stage.get('path', '').replace('\\', '/')
        if 'docs/win/football/' not in path or not path.endswith('.json'):
            continue
        path = 'docs/win/football/' + path.split('docs/win/football/', 1)[1]
        name = Path(path).stem
        try:
            d = json.loads(source_file(settings['reports_repository'], settings['reports_branch'], path))
            env = d['environment']
            if (str(env['github_run_id']), str(env.get('github_run_attempt', '1'))) not in ids:
                raise ValueError('different workflow run')
            if stage.get('finished_at_utc') and stage['finished_at_utc'] != d.get('finished_at_utc'):
                raise ValueError('different stage time')
            messages = []
            odds = set()
            filtered = False
            date_scoped = row['key'] == 'prop_engine' and bool(d['warnings'])
            for warning in d['warnings']:
                msg = warning['message']
                detail = warning.get('details') or {}
                if row['key'] == 'prop_engine':
                    if name == 'build_prop_selections' and 'unmatched_rows' in detail:
                        msg = prop_selection_day(settings, d, detail, row['prop_day'])
                    elif name == 'prop_organizer' and 'missing_engine_projection_rows' in detail:
                        msg = prop_organizer_day(settings, d, detail, row['prop_day'])
                    else:
                        date_scoped = False
                        msg += ' (Game-date scope unverified.)'
                    if msg is None:
                        filtered = True
                        continue
                    messages.append(msg.strip())
                    continue
                if 'Current weekly odds unavailable' in msg and detail.get('game_id'):
                    if 'missing_odds' in row:
                        filtered = True
                        continue
                    odds.add(detail['game_id'])
                    continue
                if name == 'build_qb_map' and 'count' in detail and 'depth' in msg:
                    msg = quarterback_context(settings, row, detail)
                    if msg is None:
                        filtered = True
                        row['other_qbs'] = detail['count']
                        continue
                elif name == 'build_weekly_schedule' and 'count' in detail and 'odds' in msg:
                    if 'week_missing' in row:
                        filtered = True
                        continue
                    msg = f"{detail['count']} scheduled games had no usable ESPN odds."
                else:
                    msg += ' ' + ', '.join(f'{k}={v}' for k, v in detail.items() if isinstance(v, (int, float)))
                messages.append(msg.strip())
            if odds:
                messages.append(f'Current odds unavailable for {len(odds)} games. Existing opening history retained where available.')
            if not messages and not filtered:
                raise ValueError('no warning details')
            results[name] = messages
            if date_scoped:
                row.setdefault('prop_scoped_reports', set()).add(name)
        except FETCH_ERRORS + (AttributeError, IndexError, OverflowError) as exc:
            scope = ' Previous-day impact could not be verified.' if row['key'] == 'prop_engine' else ''
            results[name] = [f'{name}.py reported a warning. Details unavailable ({exc}).{scope}']
    return results


def upcoming(doc, settings, stamp):
    spec = settings['log']
    text = source_file(spec['repository'], spec['branch'], settings['status_csv'])
    day = doc['game_date_new_york']
    games = [g for g in csv.DictReader(io.StringIO(text)) if g['game_date'] == day]
    if not games or len(games) != doc['counts']['scheduled_games']:
        return False
    if len({g['game_id'] for g in games if g['game_id']}) != len(games):
        return False
    return all(g['game_state'] in ('FUT', 'PRE') and g['is_final'].lower() == 'false'
               and abs((stamp - parse_dt(g['status_observed_at'])).total_seconds()) <= 1800
               for g in games)


INFO_HEADINGS = {'Model health and validation', 'Historical IDs', 'Future IDs',
                 'Successful fallbacks', 'Other teams'}


def quarterback_context(settings, row, detail):
    """The report samples only ten QBs. Verify the full list before ruling teams out."""
    count = int(detail['count'])
    generic = f"{count} roster QBs lack depth entries. Today's matchup impact is unverified."
    if 'teams' not in row:
        return generic
    if not row['teams']:
        return None
    try:
        def records(key):
            raw = source_file(settings['reports_repository'], settings['reports_branch'], settings[key])
            return list(csv.DictReader(io.StringIO(raw)))
        names = {t['canonical_team']: t['team_abbr'] for t in records('team_master')}
        teams = {names[t] for t in row['teams']}
        qbs = records('qb_map')
        gaps = [q for q in qbs if not q['depth_chart_rank'].strip()]
        ids = {(q['team_abbr'], q['player_id']) for q in gaps}
        if len(ids) != count or len(gaps) != count or not all(
                (q['team_abbr'], str(q['player_id'])) in ids for q in detail.get('examples', [])):
            return generic
        if not teams.issubset({q['team_abbr'] for q in qbs}):
            return generic
        affected = [q for q in gaps if q['team_abbr'] in teams]
        missing_starter = sorted(teams - {q['team_abbr'] for q in qbs if q['starter_flag'] == '1'})
        if not affected and not missing_starter:
            return None
        parts = []
        if affected:
            players = ', '.join(f"{q['qb_name']} ({q['team_abbr']})" for q in affected)
            parts.append(f"Missing from today's QB depth charts — {players}.")
        if missing_starter:
            parts.append('No mapped starter for ' + ', '.join(missing_starter) + '.')
        else:
            parts.append("The QB map lists a starter for each team playing today.")
        return ' '.join(parts)
    except FETCH_ERRORS:
        return generic


def calibration_detail(log, settings, total):
    spec = settings['log']
    data = source_file(spec['repository'], spec['branch'], settings['calibration_log'])
    start = re.search(r'validate_juice_config RUN (\S+)', data)
    run = parse_dt(start[1]) if start else None
    if not run or not log['validation_time'] or abs((run-log['validation_time']).total_seconds()) > 60:
        raise ValueError('unmatched validation run')
    warnings = [line.split(' | ') for line in data.splitlines() if ' | WARNING | ' in line]
    if len(warnings) != total or 'STATUS: SUCCESS' not in data or not all(
            len(w) >= 4 and w[2] == 'UNSAFE ADJUSTED DECIMAL POSSIBLE' for w in warnings):
        raise ValueError('unconfirmed calibration categories')
    labels = {'nhl_moneyline_juice.csv': 'moneyline', 'nhl_puck_line_juice.csv': 'puck line',
              'nhl_total_juice.csv': 'totals'}
    groups = Counter(labels.get(w[3], w[3]) for w in warnings)
    numbers = ', '.join(f'{n} {label}' for label, n in groups.most_common())
    return (f'Calibration passed with 0 errors. {total} settings ({numbers}) can produce '
            'decimal odds of 1.00 or less at extreme input values. The validator checks configuration rules, '
            'so this count does not measure affected games.')


def group_logs(log, settings, sections, today, inc):
    skipped = defaultdict(Counter)
    fallback = defaultdict(set)
    other = []
    for line in log['warnings']:
        match = re.search(r'blank game_id in .*?(\d{4}_\d\d_\d\d)_([\w]+)\.csv', line)
        calibration = re.search(r'NHL Stage 02 calibration validation complete: 0 errors, (\d+) warning', line)
        if match:
            try:
                day = datetime.strptime(match[1], '%Y_%m_%d').date()
            except ValueError:
                other.append(line)
                continue
            title = 'Historical IDs' if day < today else 'Future IDs' if day > today else "Today's missing IDs"
            skipped[title, match[2].upper()][day.isoformat()] += 1
        elif line.startswith('WAR TOI FALLBACK |') and line.count('|') >= 3:
            _, game, source, _ = line.split('|', 3)
            fallback[source.strip()].add(game.strip())
        elif calibration and settings.get('calibration_log'):
            try:
                other.append(calibration_detail(log, settings, int(calibration[1])))
            except FETCH_ERRORS:
                other.append(line + ' Matching detail report unavailable.')
        else:
            other.append(line)
    for source, games in fallback.items():
        if inc.get('successful_fallbacks', True):
            desc = 'official NHL event summaries' if source == 'NHL_EVENT_SUMMARY' else source
            text = f'Time on ice recovered for {len(games)} games using {desc} after the primary lookup failed.'
            if log['war_verified']:
                text += f" WAR verification covered {log['war_verified']} games."
            sections.setdefault('Successful fallbacks', []).append(text)
    for title in ("Today's missing IDs", 'Historical IDs', 'Future IDs'):
        if not inc.get({'Historical IDs':'historical_ids','Future IDs':'future_ids'}.get(title,'log_warnings'), True):
            continue
        for (period, league), dates in skipped.items():
            if title != period:
                continue
            label = 'Ligue 1' if league == 'LIGUE1' else league
            n = sum(dates.values())
            counts = ', '.join(f'{day} ({v})' for day, v in sorted(dates.items()))
            description = 'row with a blank game ID' if n == 1 else 'rows with blank game IDs'
            msg = f"{label} — {n} skipped {description} · {counts}"
            sections.setdefault(title, []).append(msg)
    return other


def clean_message(line):
    line = re.sub(r'^(?:WARN(?:ING)?|ERROR|FATAL):\s*', '', line, flags=re.I)
    line = re.sub(r'https?://\S+', '[URL]', line)
    line = re.sub(r'(?i)(password|token|secret|api[_-]?key|authorization)\s*[:=].*', r'\1=[redacted]', line)
    return line[:450]


def football_today(key, doc, settings, now, tz, row):
    """Match artifacts to today's schedule by game ID, never by weekly totals."""
    league = doc['leagues'][key]
    paths = league['artifacts'] if key == 'nfl' else league['paths']

    def read(name):
        ref = paths[name]
        path = ref['path'] if isinstance(ref, dict) else ref
        prefix = f'docs/win/football/{key}/'
        path = path.replace('\\', '/')
        if prefix not in path:
            raise ValueError('Unknown football source')
        content = source_file(settings['reports_repository'], settings['reports_branch'],
                              prefix + path.split(prefix, 1)[1])
        reader = csv.DictReader(io.StringIO(content))
        if 'game_id' not in (reader.fieldnames or []):
            raise ValueError('Missing game ID column')
        records = {}
        for entry in reader:
            gid = entry['game_id']
            if not gid or gid in records:
                raise ValueError(f'Invalid or repeated ID in {name}')
            records[gid] = entry
        return records

    schedule = read('weekly_schedule')
    if not schedule or len(schedule) != league['counts']['scheduled_games']:
        raise ValueError('Weekly schedule and health report disagree')
    today = now.astimezone(tz).date()
    games = {}
    for gid, game in schedule.items():
        kickoff = parse_dt(game.get('kickoff_utc') or game.get('commence_time'))
        if not kickoff:
            raise ValueError(f'Kickoff unknown for {gid}')
        local = kickoff.astimezone(tz)
        if local.date() == today:
            games[gid] = local
    row['teams'] = {schedule[g][side] for g in games for side in ('away_team','home_team')}
    row['games'] = [f"{schedule[g]['away_team']} {'vs.' if schedule[g].get('neutral_site') == '1' else 'at'} {schedule[g]['home_team']} · {t:%I:%M %p %Z}"
                    for g, t in sorted(games.items(), key=lambda pair: pair[1])]
    available = {g for g, game in schedule.items() if game['odds_available'] in ('1','True','true')}
    due = {g for g, t in games.items() if t > now}
    if key == 'nfl':
        finals = read('final_scores')
        due -= {g for g, game in finals.items() if game['status'].lower().startswith('final')}
    row['missing_odds'] = due - available
    row['week_missing'] = set(schedule) - available
    if not games:
        return {}
    merged = read('projection' if key == 'nfl' else 'merged')
    predictions = merged if key == 'nfl' else read('predictions')
    selected = read('selected_bets' if key == 'nfl' else 'selected')
    if not set(selected).issubset(schedule):
        raise ValueError('Selected picks outside schedule')
    flags = [entry[market + '_selected'] for gid, entry in selected.items()
             if gid in games for market in ('ml','spread','total')]
    if any(v not in ('0','1') for v in flags):
        raise ValueError('Invalid selection flags')
    return dict(scheduled_games=len(games), sportsbook_games=len(games.keys() & available),
                prediction_games=len(games.keys() & predictions.keys()),
                merged_games=len(games.keys() & merged.keys()), selected_bets=flags.count('1'))


EMPTY_SLATE_OUTPUTS = {
    'nhl': {'Predictions', 'Sportsbook', 'Games', 'Merge', 'Juice', 'EV Kelly',
            'Secondary Signals', 'Select', 'Final Scores', 'Graded'},
    'soccer': {'Games Master', 'Normalized Predictions', 'Normalized Sportsbook',
               'Merge', 'Juice', 'Edges', 'Select', 'Locked Select'},
}
SOCCER_FIXTURE_LEAGUES = {'bundesliga', 'la_liga', 'epl', 'mls', 'serie_a', 'ligue_1'}


def current_day_log(doc, row, log, now, tz):
    """Verify the report and local log independently belong to the current New York date."""
    today = now.astimezone(tz).date()
    day = doc.get('report_date') or doc.get('game_date_new_york')
    return bool(
        str(day).replace('-', '_') == today.strftime('%Y_%m_%d')
        and row['timestamp'] and row['timestamp'].astimezone(tz).date() == today
        and not row['stale'] and log.get('when')
        and log['when'].astimezone(tz).date() == today
        and '[STALE]' not in log['timing']
    )


def confirmed_empty_slate(key, doc, row, log, now, tz):
    """Zero reported counts alone are not sufficient evidence that no games were scheduled."""
    if (key not in EMPTY_SLATE_OUTPUTS or row['color'] != 'good'
            or not current_day_log(doc, row, log, now, tz)):
        return False
    counts = doc.get('counts') or {}
    required = ('scheduled_games', 'prediction_games', 'sportsbook_games',
                'merged_games', 'selected_bets')
    if any(type(counts.get(name)) is not int or counts[name] != 0 for name in required):
        return False
    if key == 'nhl':
        official_schedule = any(s.get('name') == 'Official Schedule'
                                and s.get('exists') is True
                                and s.get('matched_files') for s in stages_of(doc))
        return bool(official_schedule and log.get('nhl_empty_slate')
                    and log['outcome'] in ('SUCCESS', 'Health reported healthy', 'Health step completed'))
    today = now.astimezone(tz).strftime('%Y_%m_%d')
    fixture_counts = log.get('soccer_fixture_counts') or {}
    return (log['outcome'] == 'SUCCESS'
            and all(fixture_counts.get((today, league)) == {0}
                    for league in SOCCER_FIXTURE_LEAGUES))


def previous_prop_report_health(doc, row, expanded, sections):
    """Do not display the weekly warning-report count as a previous-day count."""
    health = doc.get('report_health')
    if not isinstance(health, dict):
        return
    info = sections['Model health and validation']
    info[:] = [v for v in info if not v.startswith('Report Health:')]
    if 'failed_reports' not in health:
        return
    failed = health['failed_reports']
    text = f'Report Health: Failed Reports: {failed}'
    if row.get('prop_day'):
        scoped = row.get('prop_scoped_reports', set())
        if ('warning_reports' in health and len(expanded) == len(scoped) == health['warning_reports']):
            affected = sum(bool(expanded[name]) for name in scoped)
            text += f'; Warning Reports ({row["prop_day"].isoformat()}): {affected}'
        elif health.get('warning_reports'):
            text += '; Previous-day warning report count unverified'
    info.append(text)


def prepare(row, doc, settings, cfg, now, tz):
    report = cfg['report']
    inc = report['include']
    disabled = [k for k, enabled in settings.get('leagues', {}).items() if not enabled]
    for league in disabled:
        doc.get('leagues', {}).pop(league, None)
    key = row['key']
    today = now.astimezone(tz).strftime('%Y_%m_%d')
    if key == 'prop_engine' and inc.get('warnings'):
        row['prop_day'] = now.astimezone(ZoneInfo('America/New_York')).date() - timedelta(days=1)
    daily = None
    scope_error = None
    if key in ('nfl', 'cfb') and doc:
        daily = {}
        try:
            daily = football_today(key, doc, settings, now, tz, row)
        except FETCH_ERRORS as exc:
            scope_error = f"Today's counts unavailable ({exc})."
    elif key != 'prop_engine' and doc:
        day = doc.get('report_date') or (doc.get('game_date_new_york') if key != 'ufc' else None)
        if str(day).replace('-', '_') != today:
            daily = {}
            if key != 'ufc' or not day:
                scope_error = "Today's counts unavailable. Report date differs or is missing."
    sections = gather(doc, cfg, now)
    if scope_error:
        sections['Data unavailable'] = [scope_error]
    if inc.get('warnings') and row.get('missing_odds'):
        sections['Warnings'].append(f"Today's upcoming games without odds: {len(row['missing_odds'])}")
    if key == 'ufc' and daily == {}:
        sections['Missing predictions, odds and IDs'] = []
        sections['Missing output files'] = []
    spec = settings.get('log')
    if inc.get('local_logs') and spec and spec.get('enabled', True):
        try:
            log = log_details(spec, report, now, tz)
            row['log'] = log
            same = (log['when'] and row['timestamp'] and not row['stale']
                    and '[STALE]' not in log['timing']
                    and abs((log['when'] - row['timestamp']).total_seconds()) <= report['log_match_minutes'] * 60)
            if same and log['outcome'] in ('FAILED', 'FAILURE', 'ERROR'):
                row.update(status='Failed (log)', color='bad')
            elif (same and row['color'] == 'unknown' and row['health'] == 'healthy'
                  and log['outcome'] == 'SUCCESS' and not log['errors']):
                row.update(status='Success (log)', color='good')
            elif (key == 'basketball' and row['color'] == 'unknown'
                  and row['health'] == 'healthy' and log['outcome'] == 'SUCCESS'
                  and not log['errors'] and current_day_log(doc, row, log, now, tz)):
                row.update(status='Success (local log)', color='good')
                row['note'] = ('Today’s local run completed successfully. The separate health JSON '
                               'is healthy, but its workflow completion is not linked to that local run.')
            if not same and log['outcome'] in ('FAILED', 'FAILURE', 'ERROR'):
                row['note'] = 'The failed log could not be matched to this health report.'
            if inc.get('log_errors'):
                sections['Log errors'] = log['errors']
            if inc.get('log_warnings'):
                sections['Log warnings'] = group_logs(log, settings, sections, now.astimezone(tz).date(), inc)
            if inc.get('missing_outputs') and confirmed_empty_slate(key, doc, row, log, now, tz):
                expected = EMPTY_SLATE_OUTPUTS[key]
                sections['Missing output files'] = [
                    item for item in sections['Missing output files']
                    if not (item.split(':', 1)[0] in expected and ': STATUS: NO OUTPUT;' in item)
                ]
                row['note'] = 'No scheduled games today. Daily game-dependent outputs are not expected.'
        except FETCH_ERRORS as exc:
            sections['Log unavailable'] = [str(exc)]
    if inc.get('missing_outputs') and inc.get('check_nhl_finals') and settings.get('status_csv') and row['timestamp']:
        missing = sections['Missing output files']
        pending = [x for x in missing if x.startswith(('Final Scores:', 'Graded:')) and 'NO OUTPUT' in x]
        try:
            if pending and upcoming(doc, settings, row['timestamp']):
                sections['Missing output files'] = [x for x in missing if x not in pending]
                if inc.get('show_expected_outputs', False):
                    row['note'] = 'All scheduled games were upcoming. Final scores and grading were not yet due.'
        except FETCH_ERRORS:
            row['note'] = 'Could not verify game status. Missing outputs remain flagged.'
    expanded = {}
    if (inc.get('warnings') and (inc.get('expand_stage_warnings') or key == 'prop_engine')
            and settings.get('reports_repository')):
        expanded = stage_messages(doc, settings, row)
    if key == 'prop_engine' and inc.get('model_health'):
        previous_prop_report_health(doc, row, expanded, sections)
    if row.get('other_qbs'):
        sections['Other teams'] = [f"{row['other_qbs']} QB depth gaps, none on today's teams."]
    if key == 'nfl' and 'missing_odds' in row:
        sections['Model health and validation'] = [
            v for v in sections['Model health and validation']
            if not v.startswith('Report Health: Failed Reports: 0; Warning Reports:')]
    seen = set()
    row['sections'] = {}
    for title, values in sections.items():
        items = []
        for value in values:
            if title in ('Warnings', 'Log warnings', 'Missing predictions, odds and IDs') and any(
                    re.search(r'(?<![a-z])' + re.escape(k) + r'(?![a-z])', value, re.I) for k in disabled):
                continue
            match = re.search(r'([\w-]+)\.(?:json|py)(?: status is|:) WARNING', value)
            if match and title == 'Missing predictions, odds and IDs' and inc.get('warnings'):
                continue
            messages = expanded.get(match[1], [match[1]+'.py reported a warning.']) if match else [value]
            for message in messages:
                msg = clean_message(message)
                omitted = re.search(r'NCAAM: (?:Scheduled Missing Predictions: )?(\d+)(?: .*DRatings|$)', msg, re.I)
                if omitted and 'DRatings' in msg:
                    msg = f'NCAAM — {omitted[1]} scheduled games omitted because DRatings predictions were unavailable.'
                if omitted and 'Missing Predictions' in msg and '[' not in msg and any(
                        x.startswith('ncaam — '+omitted[1]+' scheduled') for x in seen):
                    continue
                if msg.lower() in seen or not msg:
                    continue
                if msg == 'STATUS: WARNING' and (items or row['sections'].get('Warnings')):
                    continue
                seen.add(msg.lower())
                items.append(msg)
        if items:
            row['sections'][title] = items
    row['counts'] = []
    if inc.get('counts') and daily is not None:
        if daily:
            row['counts'].append([key.upper(), *[v if v or report['include_zero_counts'] else '—'
                for v in (daily[k] for k in ('scheduled_games', 'prediction_games', 'sportsbook_games', 'merged_games', 'selected_bets'))]])
    elif inc.get('counts'):
        groups = [(k.upper(), d.get('counts', {})) for k, d in doc.get('leagues', {}).items()]
        if doc.get('counts'):
            groups.append((row['label'], doc['counts']))
        for league, counts in groups:
            if not counts:
                continue
            if inc.get('detailed_counts'):
                detail = ' · '.join(f'{fmt(k)} {v}' for k, v in counts.items()
                                     if 'locked' not in k.lower() and isinstance(v, (int, float)) and (v or report['include_zero_counts']))
                if detail:
                    row.setdefault('extra', []).append(league + ' — ' + detail)
            def cell(*keys):
                for key in keys:
                    if key in counts:
                        return counts[key] if counts[key] or report['include_zero_counts'] else '—'
                return '—'
            row['counts'].append([league, cell('scheduled_games','feature_fights'),
                cell('prediction_games','projection_games','prediction_fights'),
                cell('sportsbook_games','sportsbook_fights'), cell('merged_games'),
                cell('selected_bets')])


def build(cfg, root):
    now = datetime.now(timezone.utc)
    tz = ZoneInfo(cfg['report']['timezone'])
    rows = []
    for key, settings in cfg['pipelines'].items():
        if not settings.get('enabled', True):
            continue
        path = root / 'frontend' / 'data' / 'pipeline_health' / f'{key}.json'
        problem = None
        try:
            doc = json.loads(path.read_text(encoding='utf-8-sig'))
            if not isinstance(doc, dict):
                raise ValueError('Invalid JSON report')
            status, color = status_of(doc)
        except (OSError, ValueError, TypeError) as exc:
            problem = str(exc)
            doc, status, color = {}, 'Unavailable', 'bad'
        stamp = parse_dt(doc.get('generated_at_utc'))
        age = (now-stamp).total_seconds()/3600 if stamp else None
        stale = age is None or age < -0.25 or age > cfg['report']['freshness_hours']
        row = dict(key=key, label=settings['label'], status=status, color=color,
                   health=doc.get('status'), stale=stale, age=age, timestamp=stamp)
        prepare(row, doc, settings, cfg, now, tz)
        if problem:
            row['sections']['Report unavailable'] = [problem]
        rows.append(row)
    return now, tz, rows


# Daily records and published market summaries use independent source lists.
SOCCER_NAMES = {'bundesliga': 'Bundesliga', 'epl': 'EPL', 'laliga': 'La Liga',
                'ligue1': 'Ligue 1', 'mls': 'MLS', 'seriea': 'Serie A'}
BASKETBALL = ('NBA', 'NCAAM', 'WNBA')
DETAIL_FIELDS = {
    'NHL': 'away_team home_team market_type bet_side line bet_result',
    'CFB': 'away_team home_team home_spread total selections wins losses pushes',
    'NFL': 'away_team home_team market selection result',
    'NFL Props': 'player_name pick pick_prob prop_type final_stat grade',
    'MLB': 'game_time home_team away_team market_type bet_side line bet_result',
    'UFC': 'fighter_1 fighter_2 bet match_result',
    'All Soccer': 'league home_team away_team market side bet_result',
    **{k: 'home_team away_team bet_side market_type bet_result' for k in BASKETBALL},
}
RESULT_ERRORS = FETCH_ERRORS + (OverflowError, IndexError, AttributeError)


def read_results_file(repo, branch, path):
    # Raw contents allow seasonal CSVs larger than the inline base64 limit.
    if not re.fullmatch(r'[\w.-]+/[\w.-]+', repo) or '..' in path.split('/'):
        raise ValueError('Invalid result source')
    url = f'https://api.github.com/repos/{repo}/contents/{quote(path)}?ref={quote(branch, safe="")}'
    req = Request(url, headers={'Accept': 'application/vnd.github.raw+json',
                                'User-Agent': 'bet-tracker-health'})
    if os.getenv('GITHUB_TOKEN'):
        req.add_unredirected_header('Authorization', 'Bearer ' + os.environ['GITHUB_TOKEN'])
    with urlopen(req, timeout=25) as response:
        return response.read().decode('utf-8-sig')


def result_csv(text, required):
    reader = csv.DictReader(io.StringIO(text.lstrip('\ufeff')))
    missing = set(required) - set(reader.fieldnames or [])
    if missing:
        raise ValueError('Missing fields ' + ', '.join(sorted(missing)))
    for record in reader:
        if None in record or None in record.values():
            raise ValueError(f'Malformed CSV row {reader.line_num}')
        yield {k: v.strip() for k, v in record.items()}


def result_date(value):
    return datetime.strptime(value.replace('_', '-'), '%Y-%m-%d').date()


def day_sources(name, spec, branch, day):
    repo = spec['repository']
    path = spec['graded'].replace('{date}', day.strftime('%Y_%m_%d'))
    if '{week}' in path:
        directory, pattern = path.rsplit('/', 1)
        endpoint = f'contents/{quote(directory)}?ref={quote(branch, safe="")}'
        listing = github_json(repo, endpoint)
        if not isinstance(listing, list) or len(listing) >= 1000:
            raise ValueError('Incomplete weekly file list')
        rx = re.escape(pattern).replace(re.escape('{week}'), r'\d+')
        files = sorted(x['name'] for x in listing if re.fullmatch(rx, x['name']))
        if not files:
            raise ValueError('No weekly grades found')
        for filename in files:
            yield read_results_file(repo, branch, directory + '/' + filename)
        return
    try:
        yield read_results_file(repo, branch, path)
    except HTTPError as exc:
        if exc.code != 404 or 'selected' not in spec:
            raise
        # Daily graders may omit zero-pick dates. Check selections first.
        selected = spec['selected'].format(date=day.strftime('%Y_%m_%d'))
        try:
            picks = read_results_file(repo, branch, selected)
        except HTTPError as missing:
            if name != 'UFC' or missing.code != 404:
                raise
            # Verify the UFC selection directory exists before assuming no card.
            folder, file = selected.rsplit('/', 1)
            listing = github_json(repo, f'contents/{quote(folder)}?ref={quote(branch, safe="")}')
            if (not isinstance(listing, list) or len(listing) >= 1000
                    or not any(x['name'].endswith('_ufc_select.csv') for x in listing)
                    or any(x['name'] == file for x in listing)):
                raise ValueError('UFC date could not be verified')
            return
        if list(result_csv(picks, ['match_date'])):
            raise ValueError('Selections exist but grading file is unavailable')


def count_value(value):
    n = int(value)
    if n < 0:
        raise ValueError('Negative count')
    return n


def outcome(raw):
    value = raw.strip().lower()
    return {'w':'W', 'win':'W', 'won':'W', 'l':'L', 'loss':'L', 'lost':'L',
            'p':'P', 'push':'P', 'void':'V', 'voided':'V',
            'pending':'U', 'ungraded':'U', 'missing score':'U', '':'U'}.get(value, 'U')


def cfb_picks(r):
    selected = count_value(r['selected_bets'])
    if not selected:
        return [], Counter()
    choices, grades = [], Counter()
    for market, label in [('ml','ML'), ('spread','Spread'), ('total','Total')]:
        if not count_value(r[market+'_selected']):
            continue
        side = r[market+'_selection'].lower()
        if market == 'total' and side in ('over','under'):
            choice = side.title() + ' ' + (r.get('total_line') or r['total'])
        elif market != 'total' and side in ('home','away'):
            choice = r[side+'_team']
            if market == 'spread':
                line = r.get('spread_line') or r.get('spread_'+side+'_line')
                number = float(line) if line else float(r['home_spread']) * (1 if side=='home' else -1)
                choice += f' {number:+g}'
        else:
            raise ValueError('Invalid CFB selection')
        grade = r[market+'_grade']
        choices.append(f'{label} {choice} ({grade.title()})')
        grades[outcome(grade)] += 1
    if selected != len(choices) or any(grades[g] != count_value(r[k])
                                       for g,k in zip('WLP', ('wins','losses','pushes'))):
        raise ValueError('Inconsistent CFB grades for game ' + r['game_id'])
    return choices, grades


def day_league(name, spec, branch, day):
    fields = DETAIL_FIELDS[name].split()
    required = set(fields) - {'selections'}
    if name == 'CFB':
        required.update('game_id selected_bets ml_selected spread_selected total_selected'.split())
    groups = defaultdict(list)
    seen = set()
    for data in day_sources(name, spec, branch, day):
        headers = next(csv.reader(io.StringIO(data.lstrip('\ufeff'))), [])
        date_field = 'match_date' if name == 'All Soccer' or (name == 'UFC' and 'game_date' not in headers) else 'game_date'
        for r in result_csv(data, required | {date_field}):
            if result_date(r[date_field]) != day:
                continue
            league = name
            if name == 'CFB':
                picks, grades = cfb_picks(r)
                if not picks:
                    continue
                if r['game_id'] in seen:
                    raise ValueError('Duplicate selected CFB game')
                seen.add(r['game_id'])
                r['selections'] = ' · '.join(picks)
            else:
                if name == 'All Soccer':
                    code = re.sub('[^a-z0-9]', '', r['league'].lower())
                    league = SOCCER_NAMES[code]
                    r['league'] = league
                if name == 'UFC':
                    bet = r['bet'].lower()
                    if bet in ('', 'none', 'no bet', 'no_bet', '0'):
                        continue
                    if bet in ('fighter_1', 'fighter_2'):
                        r['bet'] = r[bet]
                if name == 'NFL Props' and r['pick_prob']:
                    r['pick_prob'] = f"{float(r['pick_prob']):.2%}"
                if name == 'NFL' and r.get('line') and r['market'].lower() != 'moneyline':
                    r['selection'] += ' ' + r['line']
                grades = Counter([outcome(r[fields[-1]])])
            groups[league].append(([r[field] for field in fields], grades))
    return groups


def escaped(value):
    return html.escape(str(value), quote=True)


def compact_table(headers, lines):
    # Keep the email readable in clients that strip stylesheets.
    market = headers[-1] == 'Win %'
    records = headers[-1] == 'Selections' and headers[0] == 'League'
    parts = ['<table width="100%" cellspacing="0" cellpadding="5" style="border-collapse:collapse;font-size:12px;line-height:1.35;text-align:left">',
             '<tr bgcolor="#deebf1">']
    for i, title in enumerate(headers):
        align = 'right' if i and (market or records) else 'left'
        width = ' width="38%"' if market and not i else ''
        parts.append(f'<th align="{align}"{width}>{escaped(title)}</th>')
    parts.append('</tr>')
    palette = {'win':'#09664d', 'loss':'#a82a32', 'push':'#6b5284', 'ungraded':'#975200'}
    for i, line in enumerate(lines):
        bg = '#f1f6f8' if i % 2 else '#ffffff'
        if records and not i:
            bg = '#d5f2e8'
        parts.append(f'<tr bgcolor="{bg}">')
        for j, x in enumerate(line):
            value = escaped(x) if x != '' else '—'
            attr = ' align="right"' if j and (market or records) else ''
            if market and j == len(line)-1:
                attr += ' width="18%" style="color:#075e54;font-weight:bold"'
            elif records and (not i or j == 0):
                value = '<b>' + value + '</b>'
            elif j == len(line)-1 and str(x).lower() in palette:
                color = palette[str(x).lower()]
                value = f'<b style="color:{color}">{value}</b>'
            elif headers[j] == 'Prop Type':
                value = escaped(fmt(x))
            parts.append(f'<td{attr}>{value}</td>')
        parts.append('</tr>')
    parts.append('</table>')
    return ''.join(parts)


def record_text(grades):
    label = '–'.join(str(grades[g]) for g in 'WLP')
    for tag, word in [('V','void'), ('U','ungraded')]:
        if grades[tag]:
            label += f' · {grades[tag]} {word}'
    return label


def section_bar(label):
    return f'<h3 style="background:#15364d;color:white;padding:10px 12px;margin:20px 0 8px">{escaped(label)}</h3>'


def previous_day_html(options, day):
    total, records, details, empty, errors = Counter(), [], [], [], []
    for name, spec in options['sources'].items():
        if not spec.get('graded'):
            continue
        try:
            grouped = day_league(name, spec, options['branch'], day)
        except RESULT_ERRORS as exc:
            print('Daily grades unavailable', name, exc)
            errors.append(name)
            continue
        leagues = SOCCER_NAMES.values() if name == 'All Soccer' else [name]
        for league in leagues:
            bets = grouped.get(league, [])
            if not bets:
                empty.append(league)
                continue
            grades = Counter()
            for _, counts in bets:
                grades.update(counts)
            total.update(grades)
            records.append((league, record_text(grades), sum(grades.values())))
            if options.get('show_selections', True):
                headers = [field.replace('_',' ').title() for field in DETAIL_FIELDS[name].split()]
                details.append(f'<h4 style="color:#116466;margin:14px 0 4px">{escaped(league)} · {record_text(grades)}</h4>')
                if len(headers) > 6:
                    # Use two lines per matchup for wider CFB and MLB records.
                    split = 2 if name == 'CFB' else 3
                    rows = []
                    for values, _ in bets:
                        matchup = ' · '.join(f'{h} {v}' for h, v in zip(headers[:split], values[:split]))
                        rows.append([matchup] + values[split:])
                    details.append(compact_table(['Game'] + headers[split:], rows))
                else:
                    details.append(compact_table(headers, [values for values, _ in bets]))
    overall = 'Overall (partial)' if errors else 'Overall'
    summary = [(overall, record_text(total) if records or not errors else 'Unavailable', sum(total.values()) if records or not errors else '—')]
    parts = [section_bar(day.strftime('Bet results · %B %d, %Y')),
             compact_table(['League','Wins – Losses – Pushes','Selections'], summary + records)]
    if empty:
        parts.append('<p><b>No Bets in</b> ' + escaped(', '.join(empty)) + '</p>')
    if errors:
        parts.append('<p style="color:#a43420">Excluded from the record because grades could not be verified — ' + escaped(', '.join(errors)) + '.</p>')
    return ''.join(parts + details)


def market_rows(text):
    lines = []
    headers = next(csv.reader(io.StringIO(text.lstrip('\ufeff'))), [])
    for r in result_csv(text, ['prop_type' if 'prop_type' in headers else 'market_type']):
        if 'side_group' in r and (r['side_group'] != 'ALL' or r.get('variable') != 'ALL'):
            continue
        props = 'prop_type' in r
        if props:
            market = r['prop_type'].replace('_',' ').title()
        elif 'market' in r:
            market = {'btts':'Both teams score', 'match_odds':'Match odds', 'total25':'Total 2.5',
                      'total35':'Total 3.5'}.get(r['market'], fmt(r['market'])) + ' · ' + fmt(r['market_type'])
        else:
            market = fmt(r['market_type'])
        keys = ('wins','losses','pushes') if props else ('Win','Loss','Push')
        w,l,p = [count_value(r[k]) for k in keys]
        n = count_value(r['graded_bets' if props else 'Total'])
        if n != w+l+p:
            raise ValueError('Inconsistent market total')
        rate = r['win_rate' if props else 'Win_Pct']
        pct = f'{float(rate):.2%}' if rate and w+l else '—'
        lines.append([market, w, l, p, n, pct])
    return lines


def market_html(options):
    parts = [section_bar('Market tallies'),
             '<p style="font-size:13px">Full published records for each market. Graded totals include pushes. Win rates use the source reports.</p>']
    for league, spec in options['sources'].items():
        if not spec.get('tally'):
            continue
        parts.append(f'<h4 style="color:#116466;margin:15px 0 4px">{escaped(league)}</h4>')
        try:
            data = read_results_file(spec['repository'], options['branch'], spec['tally'])
            rows = market_rows(data)
            parts.append(compact_table(['Market','W','L','P','Graded','Win %'], rows) if rows else '<p>No market rows reported.</p>')
        except RESULT_ERRORS as exc:
            print('Market data unavailable', league, exc)
            parts.append('<p style="color:#a43420">Market report unavailable.</p>')
    return ''.join(parts)


def render(cfg, now, tz, rows):
    report = cfg['report']
    inc = report['include']
    def esc(v):
        return html.escape(str(v))
    def table(head, lines):
        style = 'padding:7px 4px;text-align:left;border-bottom:1px solid #dae2ec'
        return ('<table style="width:100%;border-collapse:collapse;font-size:13px"><tr>' +
                ''.join(f'<th style="{style};background:#eaf0f6">{esc(c)}</th>' for c in head) +
                '</tr>' + ''.join('<tr>'+''.join(f'<td style="{style}">{c}</td>' for c in line)+'</tr>' for line in lines)+'</table>')
    parts = ['<html><head><style>@media only screen and (max-width:520px){td,th{padding:4px 2px!important;font-size:11px!important;overflow-wrap:anywhere}table{width:100%!important}}</style><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"></head>'
             '<body style="margin:0;background:#eff3f7;font:15px/1.5 Arial,sans-serif;color:#142c42">'
             '<div style="max-width:780px;margin:auto;background:white;padding:18px;overflow-wrap:anywhere">',
             f'<h2 style="margin:0">{esc(report["title"])}</h2>',
             '<p style="color:#526579;margin-top:2px">'+now.astimezone(tz).strftime('%B %d, %Y · %I:%M %p %Z')+'</p>']
    options = cfg.get('results', {})
    if options.get('previous_day'):
        day = now.astimezone(ZoneInfo('America/New_York')).date() - timedelta(days=1)
        parts.append(previous_day_html(options, day))
        parts.append(section_bar('Pipeline health · today'))
    colors = {'good':'#086949','bad':'#ad2929','unknown':'#855500'}
    if inc.get('pipeline_status') or inc.get('timestamps'):
        head = ['Pipeline']
        if inc.get('pipeline_status'):
            head += ['Run', 'Alerts']
        if inc.get('timestamps'):
            head += ['JSON time', 'Age']
        lines = []
        for row in rows:
            line = ['<b>'+esc(row['label'])+'</b>']
            if inc.get('pipeline_status'):
                status = f'<b style="color:{colors[row["color"]]}">{esc(row["status"])}</b>'
                log = row.get('log', {})
                log_problem = ('[STALE]' in log.get('timing', '') or
                               log.get('outcome') in ('FAILED', 'FAILURE', 'ERROR', 'Completion unconfirmed'))
                alerts = []
                if row['color'] == 'bad':
                    alerts.append('Failed')
                if row['color'] == 'unknown':
                    alerts.append('Unconfirmed')
                if log_problem:
                    alerts.append('Log issue')
                for heading in row['sections']:
                    if heading in INFO_HEADINGS:
                        continue
                    category = {"Today's missing IDs": 'Missing IDs', 'Log warnings': 'Warnings', 'Fatal errors / failed steps': 'Errors',
                                'Missing predictions, odds and IDs': 'Coverage',
                                'Missing output files': 'Missing files'}.get(heading, heading)
                    alerts.append(category)
                if row['stale']:
                    alerts.append('Stale')
                review = ', '.join(uniq(alerts)) or '—'
                line.extend([status, f'<b style="color:#925308">{review}</b>'])
            if inc.get('timestamps'):
                line += [row['timestamp'].astimezone(tz).strftime('%b %d %H:%M %Z') if row['timestamp'] else 'Unknown',
                         f'{row["age"]:.1f} h' if row['age'] is not None else '—']
                if row['stale'] and not inc.get('pipeline_status'):
                    line[-1] += ' STALE'
            lines.append(line)
        parts.append(table(head,lines))
    for row in rows:
        log = row.get('log')
        if row['key'] == 'ufc' and not row['counts'] and not row['sections'] and row['color'] == 'good' and log and log['outcome'] == 'SUCCESS' and '[STALE]' not in log['timing']:
            continue
        if not (log or row['sections'] or row['counts'] or row.get('note')):
            continue
        parts.append(f'<h3 style="border-top:2px solid #146b74;padding-top:10px;margin:24px 0 6px">{esc(row["label"])}</h3>')
        for title, values in sorted(row['sections'].items(), key=lambda pair: pair[0] in INFO_HEADINGS):
            limit = int(report['log_items_per_category'] if title in ('Log errors','Log warnings') else report['max_items_per_section'])
            parts.append('<b>'+esc(title)+'</b><ul style="padding-left:20px;margin:2px 0 10px">')
            parts.extend('<li>'+esc(v)+'</li>' for v in values[:limit])
            if len(values)>limit:
                parts.append(f'<li>{len(values)-limit} additional items</li>')
            parts.append('</ul>')
        if row.get('note'):
            parts.append('<p>'+esc(row['note'])+'</p>')
        if inc.get('counts') and row.get('games'):
            parts.append('<p>' + '<br>'.join(esc(game) for game in row['games']) + '</p>')
        if row['counts']:
            parts.append(table(['League','Games' if row['key']!='ufc' else 'Fights','Pred.','Odds','Merged','Bets'],
                               [[esc(v) for v in line] for line in row['counts']]))
        for detail in row.get('extra', []):
            parts.append(f'<p style="font-size:13px">{esc(detail)}</p>')
        if log:
            name = esc(log['name'])
            if inc.get('log_links'):
                name = f'<a style="color:#166485" href="{esc(log["link"])}">{name}</a>'
            parts.append(f'<p style="font-size:13px;color:#44586b">Log · <b>{esc(log["outcome"])}</b> · {esc(log["timing"])}<br>{name}</p>')
    if options.get('market_tallies'):
        parts.append(market_html(options))
    parts.append('<p style="font-size:12px;color:#506074">Game counts use the report date in New York. Pipeline warnings may cover earlier data. A successful run may still have warnings. A dash indicates an unavailable or hidden value.</p></div></body></html>')
    return ''.join(parts)


def send(cfg, html_body, rows):
    required = ['SMTP_HOST', 'SMTP_PORT', 'SMTP_USER', 'SMTP_PASSWORD', 'EMAIL_FROM', 'EMAIL_TO']
    missing = [k for k in required if not os.getenv(k)]
    if missing:
        raise RuntimeError('Missing GitHub Actions secrets: ' + ', '.join('PIPELINE_EMAIL_' + k.removeprefix('SMTP_') if False else {'SMTP_HOST':'PIPELINE_EMAIL_SMTP_HOST','SMTP_PORT':'PIPELINE_EMAIL_SMTP_PORT','SMTP_USER':'PIPELINE_EMAIL_SMTP_USER','SMTP_PASSWORD':'PIPELINE_EMAIL_SMTP_PASSWORD','EMAIL_FROM':'PIPELINE_EMAIL_FROM','EMAIL_TO':'PIPELINE_EMAIL_TO'}[k] for k in missing))
    recipients = [addr for _, addr in getaddresses([os.environ['EMAIL_TO']]) if addr]
    if not recipients:
        raise RuntimeError('EMAIL_TO contains no valid recipient addresses')
    message = EmailMessage()
    message['From'] = formataddr((cfg['email'].get('from_name', 'Bet Tracker'), os.environ['EMAIL_FROM']))
    message['To'] = ', '.join(recipients)
    message['Subject'] = cfg['email'].get('subject_prefix', '[Bet Tracker] Pipeline Health') + ' | ' + datetime.now(timezone.utc).strftime('%Y-%m-%d')
    message.set_content('Pipeline health report is attached as HTML in this message. Use an HTML-capable email client.')
    message.add_alternative(html_body, subtype='html')
    host, port = os.environ['SMTP_HOST'], int(os.environ['SMTP_PORT'])
    security = cfg['email'].get('smtp_security', 'starttls').lower()
    context = ssl.create_default_context()
    if security == 'ssl':
        client = smtplib.SMTP_SSL(host, port, timeout=30, context=context)
    elif security == 'starttls':
        client = smtplib.SMTP(host, port, timeout=30)
    else:
        raise ValueError('smtp_security must be starttls or ssl')
    with client:
        client.ehlo()
        if security == 'starttls':
            client.starttls(context=context)
            client.ehlo()
        client.login(os.environ['SMTP_USER'], os.environ['SMTP_PASSWORD'])
        client.send_message(message)
    print('Email sent to', len(recipients), 'recipient(s)')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--config', default='scripts/pipeline_health_email.yaml')
    parser.add_argument('--root', type=Path, default=ROOT)
    parser.add_argument('--output', type=Path, default=Path('pipeline_health_report.html'))
    parser.add_argument('--send', action='store_true')
    args = parser.parse_args()
    cfg = yaml.safe_load((args.root / args.config).read_text(encoding='utf-8'))
    now, tz, rows = build(cfg, args.root)
    body = render(cfg, now, tz, rows)
    args.output.write_text(body, encoding='utf-8')
    print('Report generated:', args.output, '| pipelines:', len(rows))
    for r in rows:
        print(r['label'], '|', r['status'], '|', 'STALE' if r['stale'] else 'fresh')
    if args.send:
        send(cfg, body, rows)


if __name__ == '__main__':
    main()

