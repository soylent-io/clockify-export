<?php
// Sets project billable rates from project-rates.csv (made by solidtime-import.py): each
// project's latest Clockify rate. Projects are matched by name and client. Only the
// project's rate changes; existing entries keep their own rate.
//   ORG=<organization name> ./solidtime-run.sh solidtime-apply-project-rates.php <csv dir>
// DRY_RUN=1 only reports.
use App\Models\{Client, Organization, Project};
use Illuminate\Support\Facades\DB;

$org = Organization::where('name', getenv('ORG') ?: throw new RuntimeException('ORG missing'))->sole();
$csv = (getenv('DIR') ?: throw new RuntimeException('DIR missing')).'/project-rates.csv';
$dryRun = getenv('DRY_RUN') === '1';
$stats = ['rows' => 0, 'set' => 0, 'unchanged' => 0, 'project not found' => 0];

DB::beginTransaction();
$fh = fopen($csv, 'r');
$header = fgetcsv($fh, escape: '');
while (($r = fgetcsv($fh, escape: '')) !== false) {
    $row = array_combine($header, $r);
    $stats['rows']++;
    $clientId = $row['Client'] === '' ? null
        : Client::where('organization_id', $org->id)->where('name', $row['Client'])->value('id');
    $project = Project::where('organization_id', $org->id)->where('name', $row['Project'])
        ->where('client_id', $clientId)->first();
    $rate = (int) $row['Billable Rate (cents)'];
    if ($project === null) {
        $stats['project not found']++;
    } elseif ($project->billable_rate === $rate) {
        $stats['unchanged']++;
    } else {
        Project::whereKey($project->id)->update(['billable_rate' => $rate]);
        $stats['set']++;
    }
}
fclose($fh);
$dryRun ? DB::rollBack() : DB::commit();
echo ($dryRun ? 'DRY RUN ' : ''), json_encode($stats), "\n";
