<?php
// Sets billable rates of imported time entries from rates.csv (made by solidtime-import.py).
// Matches entries by user email, start and end (UTC). Run after solidtime-import-csv.php:
//   ORG=<organization name> ./solidtime-run.sh solidtime-apply-rates.php <csv dir>
// DRY_RUN=1 only reports.
use App\Models\{Organization, TimeEntry};
use Illuminate\Support\Facades\DB;

$orgId = Organization::where('name', getenv('ORG') ?: throw new RuntimeException('ORG missing'))->sole()->id;
$csv = (getenv('DIR') ?: throw new RuntimeException('DIR missing')).'/rates.csv';
$dryRun = getenv('DRY_RUN') === '1';

// Imported entries of the organization, keyed by email|start|end.
$entries = [];
TimeEntry::query()
    ->join('users', 'users.id', '=', 'time_entries.user_id')
    ->where('time_entries.organization_id', $orgId)
    ->where('time_entries.is_imported', true)
    ->whereNotNull('time_entries.end')
    ->select('time_entries.id', 'time_entries.start', 'time_entries.end', 'time_entries.billable', 'users.email')
    ->orderBy('time_entries.id')
    ->chunk(5000, function ($chunk) use (&$entries) {
        foreach ($chunk as $e) {
            $key = strtolower($e->email).'|'.$e->start->format('Y-m-d H:i:s').'|'.$e->end->format('Y-m-d H:i:s');
            $entries[$key][] = ['id' => $e->id, 'billable' => $e->billable];
        }
    });

$byRate = [];
$stats = ['rows' => 0, 'matched' => 0, 'not found' => 0, 'not billable in solidtime' => 0];
$fh = fopen($csv, 'r');
fgetcsv($fh, escape: '');
while (($row = fgetcsv($fh, escape: '')) !== false) {
    [$email, $start, $end, $rate] = $row;
    $stats['rows']++;
    $key = strtolower($email).'|'.$start.'|'.$end;
    // Identical entries (same user, start, end) are consumed one per row.
    $entry = isset($entries[$key]) ? array_shift($entries[$key]) : null;
    if ($entry === null) {
        $stats['not found']++;
        continue;
    }
    if (! $entry['billable']) {
        $stats['not billable in solidtime']++;
        continue;
    }
    $byRate[(int) $rate][] = $entry['id'];
    $stats['matched']++;
}
fclose($fh);

if (! $dryRun) {
    DB::transaction(function () use ($byRate) {
        foreach ($byRate as $rate => $ids) {
            foreach (array_chunk($ids, 1000) as $chunk) {
                TimeEntry::whereIn('id', $chunk)->update(['billable_rate' => $rate]);
            }
        }
    });
}
echo ($dryRun ? 'DRY RUN ' : '').json_encode($stats), "\n";
