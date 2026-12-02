<?php
// Creates solidtime project memberships from project-members.csv (made by clockify2solidtime.py).
// People not yet in the organization are added as placeholder members, like the importer
// does. Member and project-member rates stay empty. Idempotent.
//   ORG_ID=<organization id> CSV=/tmp/project-members.csv php artisan tinker --execute="$(sed 1d solidtime-sync-project-members.php)"
// DRY_RUN=1 only reports.
use App\Enums\Role;
use App\Models\{Client, Member, Organization, Project, ProjectMember, User};
use Illuminate\Support\Facades\DB;

$org = Organization::where('id', getenv('ORG_ID') ?: throw new RuntimeException('ORG_ID missing'))->firstOrFail();
$csv = getenv('CSV') ?: throw new RuntimeException('CSV missing');
$dryRun = getenv('DRY_RUN') === '1';
$stats = ['rows' => 0, 'created' => 0, 'already member' => 0, 'project not found' => 0, 'placeholders created' => 0];

DB::beginTransaction();
$members = [];
$memberFor = function (string $email, string $name) use ($org, &$members, &$stats): Member {
    if (isset($members[$email])) {
        return $members[$email];
    }
    $member = Member::where('organization_id', $org->id)
        ->whereHas('user', fn ($q) => $q->where('email', $email))
        ->orderByRaw("role = 'placeholder'")  // prefer a real member over a placeholder
        ->first();
    if ($member === null) {
        $user = new User;
        $user->name = $name;
        $user->email = $email;
        $user->timezone = 'UTC';
        $user->is_placeholder = true;
        $user->save();
        $member = new Member;
        $member->role = Role::Placeholder->value;
        $member->organization()->associate($org);
        $member->user()->associate($user);
        $member->save();
        $stats['placeholders created']++;
    }
    return $members[$email] = $member;
};

$fh = fopen($csv, 'r');
$header = fgetcsv($fh, escape: '');
while (($r = fgetcsv($fh, escape: '')) !== false) {
    $row = array_combine($header, $r);
    $stats['rows']++;
    $clientId = $row['Client'] === '' ? null
        : Client::where('organization_id', $org->id)->where('name', $row['Client'])->value('id');
    $project = Project::where('organization_id', $org->id)->where('name', $row['Project'])
        ->where('client_id', $clientId)->first();
    if ($project === null) {
        $stats['project not found']++;
        continue;
    }
    $member = $memberFor(strtolower($row['Email']), $row['User']);
    if (ProjectMember::where('project_id', $project->id)->where('member_id', $member->id)->exists()) {
        $stats['already member']++;
        continue;
    }
    $pm = new ProjectMember;
    $pm->billable_rate = null;
    $pm->project()->associate($project);
    $pm->member()->associate($member);
    $pm->user()->associate($member->user);
    $pm->save();
    $stats['created']++;
}
fclose($fh);
$dryRun ? DB::rollBack() : DB::commit();
echo ($dryRun ? 'DRY RUN ' : ''), json_encode($stats), "\n";
