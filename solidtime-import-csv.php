<?php
// Imports projects.csv, then time-entries.csv (made by solidtime-import.py) with solidtime's
// Clockify importers, reading times in TIMEZONE (the --timezone of solidtime-import.py).
// People without an account become placeholder members. Refuses when the organization
// already has imported entries, as a second import duplicates them (FORCE=1 overrides).
//   ORG=<organization name> TIMEZONE=<tz> ./solidtime-run.sh solidtime-import-csv.php <csv dir>
// DRY_RUN=1 imports in a transaction and rolls it back.
use App\Models\{Organization, TimeEntry};
use App\Service\Import\ImportService;
use Illuminate\Support\Facades\DB;

$org = Organization::where('name', getenv('ORG') ?: throw new RuntimeException('ORG missing'))->sole();
$dir = getenv('DIR') ?: throw new RuntimeException('DIR missing');
$tz = (new DateTimeZone(getenv('TIMEZONE') ?: throw new RuntimeException('TIMEZONE missing')))->getName();
$dryRun = getenv('DRY_RUN') === '1';
$entries = fn () => TimeEntry::where('organization_id', $org->id);

if ($entries()->where('is_imported', true)->exists() && getenv('FORCE') !== '1') {
    throw new RuntimeException('organization already has imported time entries; FORCE=1 imports again');
}
DB::beginTransaction();
foreach (['clockify_projects' => 'projects.csv', 'clockify_time_entries' => 'time-entries.csv'] as $type => $file) {
    $report = app(ImportService::class)->import($org, $type, file_get_contents("$dir/$file"), $tz);
    echo $type, ': ', json_encode($report->toArray()), "\n";
}
$hours = round($entries()->whereNotNull('end')->get(['start', 'end'])
    ->sum(fn ($e) => $e->end->diffInSeconds($e->start, true)) / 3600, 2);
echo 'organization now: ', $entries()->count(), ' entries, ', $hours, " hours\n";
$dryRun ? DB::rollBack() : DB::commit();
echo $dryRun ? "DRY RUN, rolled back\n" : '';
