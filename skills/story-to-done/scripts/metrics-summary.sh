#!/bin/sh
# story-to-done end form: checks the record, records its own row in the metrics file given as $1, then prints the
# run summary's table, the recorded extras and Totals from it.
awk '
function label(s) { if (s == "qa-rounds") return "QA rounds"; if (s == "failed-items") return "Failed items"; if (s == "fix-rounds") return "Fix rounds"; if (s == "prs-merged") return "PRs merged"; if (s == "start") return "Start"; if (s == "time-to-deployment-review") return "Time to deployment review"; if (s == "qa-round-durations") return "QA round durations"; if (s == "end-state") return "End state"; return "" }
$1 == "extra" { rest = $0; sub(/^extra[ \t]+/, "", rest); i = index(rest, "\t"); s = (i > 0 ? substr(rest, 1, i - 1) : rest); if (label(s) == "") { if (bad == "") bad = "unknown extra slug " s }; next }
$1 == "start" || $1 == "end" { rest = substr($0, length($1) + 2); i = index(rest, " "); st = (i > 0 ? substr(rest, 1, i - 1) : rest)
  if (st == "") { if (bad == "") bad = "the " $1 " stamp is missing" }
  else if (st !~ /^[0-9]+([.][0-9]+)?$/) { if (bad == "") bad = "the " $1 " stamp " st " is invalid" }
  else { w = st; sub(/\..*$/, "", w); if (w + 0 >= 253402300800) { if (bad == "") bad = "the " $1 " stamp " st " is out of range" } }
  k = substr($0, length($1) + length($2) + 3); parts = split(k, f, "\t"); k = f[1]
  if (k == "end" || (parts > 1 && k == "start")) { if (bad == "") bad = "the reserved label " k }
  if ($1 == "end") for (j = 2; j <= parts; j++) if (f[j] !~ /^[0-9]+( cumulative)?$/ && f[j] != "not reported") { if (bad == "") bad = "the figure " f[j] }
  if ($1 == "start" && (k in began)) { if (bad == "") bad = "the label " k " is used twice" }
  if ($1 == "end" && (k in ended)) { if (bad == "") bad = "the label " k " ends twice" }
  began[k] = 1
  if ($1 == "end") ended[k] = 1
  next }
END { if (bad == "") exit 0; printf "metrics: the record is invalid: %s\n", bad > "/dev/stderr"; exit 1 }
' "$1" || exit $?
s1=$(date -u +%s.%N)
s2=$(date -u +%s.%N)
printf '%s\n' "$s1" "$s2" | awk '{ if ($0 !~ /^[0-9]+([.][0-9]+)?$/) { printf "metrics: the end form stamp %s is invalid\n", $0 > "/dev/stderr"; bad = 1; exit 1 } else { w = $0; sub(/\..*$/, "", w); if (w + 0 >= 253402300800) { printf "metrics: the end form stamp %s is out of range\n", $0 > "/dev/stderr"; bad = 1; exit 1 } } } END { if (NR != 2 && bad != 1) { printf "metrics: the end form stamp capture is invalid\n" > "/dev/stderr"; exit 1 } }' || exit 1
printf 'start %s end\nend %s end\n' "$s1" "$s2" >> "$1" && awk '
function span(a, b,  x, y, d) { split(a, x, "."); split(b, y, "."); d = (y[1] - x[1]) * 1000000000 + substr(y[2] "000000000", 1, 9) - substr(x[2] "000000000", 1, 9); return sprintf("%d.%09ds", int(d / 1000000000), d % 1000000000) }
function stamp(e,  s, days, era, doe, yoe, year, doy, mp, mon, day, hour, minute, second) {
  s = e; sub(/\..*$/, "", s)
  days = int(s / 86400) + 719468
  era = int(days / 146097)
  doe = days - era * 146097
  yoe = int((doe - int(doe / 1460) + int(doe / 36524) - int(doe / 146096)) / 365)
  doy = doe - (365 * yoe + int(yoe / 4) - int(yoe / 100))
  mp = int((5 * doy + 2) / 153)
  day = doy - int((153 * mp + 2) / 5) + 1
  mon = mp + (mp < 10 ? 3 : -9)
  year = yoe + era * 400 + (mon <= 2 ? 1 : 0)
  hour = int(s / 3600) % 24
  minute = int(s / 60) % 60
  second = s % 60
  return sprintf("%04d-%02d-%02dT%02d:%02d:%02dZ", year, mon, day, hour, minute, second)
}
function instant(e) { return (e == "" ? "not recorded" : stamp(e)) }
function label(s) { if (s == "qa-rounds") return "QA rounds"; if (s == "failed-items") return "Failed items"; if (s == "fix-rounds") return "Fix rounds"; if (s == "prs-merged") return "PRs merged"; if (s == "start") return "Start"; if (s == "time-to-deployment-review") return "Time to deployment review"; if (s == "qa-round-durations") return "QA round durations"; if (s == "end-state") return "End state"; return "" }
function figure(v) { return (v == "" ? "not reported" : v) }
function esc(v) { gsub(/\|/, "\\|", v); gsub(/[\r\n]+/, " ", v); return v }
BEGIN { nknown = split("qa-rounds failed-items fix-rounds prs-merged start time-to-deployment-review qa-round-durations end-state", known, " ") }
$1 == "extra" { rest = $0; sub(/^extra[ \t]+/, "", rest); i = index(rest, "\t"); extras[(i > 0 ? substr(rest, 1, i - 1) : rest)] = (i > 0 ? substr(rest, i + 1) : ""); next }
$1 == "start" || $1 == "end" { k = substr($0, length($1) + length($2) + 3); parts = split(k, f, "\t"); k = f[1]
  if (!(k in seen)) { seen[k]; order[++n] = k }
  at[$1, k] = $2; if (parts > 1) roleish[k] = 1
  if (f[2] != "") { if ($1 == "start") rt[k] = f[2]; else tok[k] = f[2] }
  if (f[3] != "") { if ($1 == "start") model[k] = f[3]; else calls[k] = f[3] }
  if ($1 == "start" && f[4] != "") effort[k] = f[4]
  next
}
END {
  print "| Role | Runtime | Model | Effort | Duration | Start | End | Tokens | Tool calls |\n|---|---|---|---|---|---|---|---|---|"
  for (i = 1; i <= n; i++) { k = order[i]; tk = figure(tok[k]); cl = figure(calls[k])
    if (tk ~ /^[0-9]+$/) { ttok += tk; ttn++ } else if (tk ~ /^[0-9]+ cumulative$/) tcu++; else tnt++
    if (cl ~ /^[0-9]+$/) { tcal += cl; tcn++ } else if (cl ~ /^[0-9]+ cumulative$/) ccu++; else cnt++
    printf "| %s | %s | %s | %s | %s | %s | %s | %s | %s |\n", esc(k), esc(rt[k] != "" ? rt[k] : (roleish[k] ? "not reported" : "command")), esc(model[k] != "" ? model[k] : (roleish[k] ? "not reported" : "not set")), esc(effort[k] != "" ? effort[k] : (roleish[k] ? "not reported" : "not set")), ((("start", k) in at) && (("end", k) in at)) ? span(at["start", k], at["end", k]) : "lost", instant(at["start", k]), instant(at["end", k]), tk, cl
  }
  a = at["start", "start"]; z = at["end", "end"]; printf "\n"
  for (i = 1; i <= nknown; i++) if (i <= nknown && (known[i] in extras)) any = 1
  if (any) for (i = 1; i <= nknown; i++) { v = (known[i] in extras ? extras[known[i]] : ""); printf "%s: %s\n", label(known[i]), (v == "" ? "not reported" : v); ne++ }
  if (ne > 0) printf "\n"
  if (a == "" || z == "") printf "Totals\n- Elapsed wall-clock: not reported (%s to %s)\n", (a == "" ? "not recorded" : a), (z == "" ? "not recorded" : z)
  else printf "Totals\n- Elapsed wall-clock: %s (%s to %s)\n", span(a, z), a, z
  printf "- Tokens: %s%s\n", (ttn > 0 ? sprintf("%.0f", ttok) : "not reported"), ((tnt + tcu) > 0 ? sprintf(" [partial: %d not reported, %d cumulative]", tnt, tcu) : "")
  printf "- Tool calls: %s%s\n", (tcn > 0 ? sprintf("%.0f", tcal) : "not reported"), ((cnt + ccu) > 0 ? sprintf(" [partial: %d not reported, %d cumulative]", cnt, ccu) : "")
}' "$1"
