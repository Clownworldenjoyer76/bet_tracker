#!/usr/bin/env python3
"""Read-only pipeline health digest; SMTP sending is optional."""
import argparse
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
from datetime import datetime, timezone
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
                validation_time=validation_time, war_verified=war_verified)


FETCH_ERRORS = (OSError, ValueError, KeyError, TypeError, HTTPException, csv.Error)


def source_file(repo, branch, path):
    if not re.fullmatch(r'[\w.-]+/[\w.-]+', repo) or '..' in path.split('/'):
        raise ValueError('Invalid report path')
    data = github_json(repo, 'contents/' + quote(path) + '?ref=' + quote(branch, safe=''))
    if not data.get('content'):
        raise ValueError('Empty or unavailable file')
    return base64.b64decode(data['content']).decode('utf-8-sig')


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
            for warning in d['warnings']:
                msg = warning['message']
                detail = warning.get('details') or {}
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
                elif name == 'build_prop_selections' and 'unmatched_rows' in detail:
                    msg = f"{detail['unmatched_rows']} unmatched prop rows across {detail['unique_unmatched_players']} players."
                    reasons = detail.get('unmatched_failure_reasons', {})
                    labels = {'espn_id_not_in_player_crosswalk': 'missing ESPN ID mappings',
                              'gsis_player_id_not_in_projection_file': 'GSIS IDs missing from projections'}
                    if reasons:
                        msg += ' ' + ', '.join(f'{n} {labels.get(k, k.replace("_", " "))}' for k, n in reasons.items()) + '.'
                elif name == 'prop_organizer' and 'missing_engine_projection_rows' in detail:
                    msg = f"{detail['missing_engine_projection_rows']} stage 1 prop rows lacked projections."
                else:
                    msg += ' ' + ', '.join(f'{k}={v}' for k, v in detail.items() if isinstance(v, (int, float)))
                messages.append(msg.strip())
            if odds:
                messages.append(f'Current odds unavailable for {len(odds)} games. Existing opening history retained where available.')
            if not messages and not filtered:
                raise ValueError('no warning details')
            results[name] = messages
        except FETCH_ERRORS as exc:
            results[name] = [f'{name}.py reported a warning. Details unavailable ({exc}).']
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


def prepare(row, doc, settings, cfg, now, tz):
    report = cfg['report']
    inc = report['include']
    disabled = [k for k, enabled in settings.get('leagues', {}).items() if not enabled]
    for league in disabled:
        doc.get('leagues', {}).pop(league, None)
    key = row['key']
    today = now.astimezone(tz).strftime('%Y_%m_%d')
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
            if not same and log['outcome'] in ('FAILED', 'FAILURE', 'ERROR'):
                row['note'] = 'The failed log could not be matched to this health report.'
            if inc.get('log_errors'):
                sections['Log errors'] = log['errors']
            if inc.get('log_warnings'):
                sections['Log warnings'] = group_logs(log, settings, sections, now.astimezone(tz).date(), inc)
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
    if inc.get('warnings') and inc.get('expand_stage_warnings') and settings.get('reports_repository'):
        expanded = stage_messages(doc, settings, row)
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
    parts = ['<html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"></head>'
             '<body style="margin:0;background:#eff3f7;font:15px/1.5 Arial,sans-serif;color:#142c42">'
             '<div style="max-width:780px;margin:auto;background:white;padding:18px;overflow-wrap:anywhere">',
             f'<h2 style="margin:0">{esc(report["title"])}</h2>',
             '<p style="color:#526579;margin-top:2px">'+now.astimezone(tz).strftime('%B %d, %Y · %I:%M %p %Z')+'</p>']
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
