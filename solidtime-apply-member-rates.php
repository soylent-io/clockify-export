<?php
// Sets member billable rates from member-rates.csv (made by solidtime-import.py): each
// person's latest Clockify rate. Members, placeholders included, are matched by email.
// Only the member's rate changes; existing entries keep their own rate.
//   ORG=<organization name> ./solidtime-run.sh solidtime-apply-member-rates.php <csv dir>
// DRY_RUN=1 only reports.
use App\Models\{Member, Organization};
use Illuminate\Support\Facades\DB;

$org = Organization::where('name', getenv('ORG') ?: throw new RuntimeException('ORG missing'))->sole();
$csv = (getenv('DIR') ?: throw new RuntimeException('DIR missing')).'/member-rates.csv';
$dryRun = getenv('DRY_RUN') === '1';
$stats = ['rows' => 0, 'set' => 0, 'unchanged' => 0, 'member not found' => 0];

DB::beginTransaction();
$fh = fopen($csv, 'r');
$header = fgetcsv($fh, escape: '');
while (($r = fgetcsv($fh, escape: '')) !== false) {
    $row = array_combine($header, $r);
    $stats['rows']++;
    $rate = (int) round((float) $row['Latest Billable Rate'] * 100);
    $members = Member::where('organization_id', $org->id)
        ->whereHas('user', fn ($q) => $q->where('email', strtolower($row['Email'])))->get();
    if ($members->isEmpty()) {
        $stats['member not found']++;
    } elseif ($members->every(fn ($m) => $m->billable_rate === $rate)) {
        $stats['unchanged']++;
    } else {
        Member::whereKey($members->modelKeys())->update(['billable_rate' => $rate]);
        $stats['set']++;
    }
}
fclose($fh);
$dryRun ? DB::rollBack() : DB::commit();
echo ($dryRun ? 'DRY RUN ' : ''), json_encode($stats), "\n";
