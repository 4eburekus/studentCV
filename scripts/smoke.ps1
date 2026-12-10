# Smoke tests for the StudentCV schema: constraints, uniqueness, cascade.
#
# ASCII-only on purpose: non-ASCII characters in .ps1 break parsing on this machine.
# Cyrillic test data is built from char codes at runtime and passed to psql
# through a UTF-8 file on stdin (not via the command line, to keep the bytes intact).
#
# Usage:  powershell -ExecutionPolicy Bypass -File scripts/smoke.ps1

$ErrorActionPreference = 'Stop'

Set-Location (Split-Path -Parent $PSScriptRoot)

$EnvFile = Join-Path (Get-Location) '.env'
if (-not (Test-Path $EnvFile)) {
    throw ".env not found. Copy .env.example to .env and fill it in."
}

$Vars = @{}
Get-Content $EnvFile | ForEach-Object {
    $line = $_.Trim()
    if ($line -and -not $line.StartsWith('#') -and $line.Contains('=')) {
        $parts = $line.Split('=', 2)
        $Vars[$parts[0].Trim()] = $parts[1].Trim()
    }
}
$DbUser = $Vars['POSTGRES_USER']
$DbName = $Vars['POSTGRES_DB']

$script:Failures = 0

function Invoke-Sql {
    <#
      Runs a SQL script inside the db container and returns combined output.

      The SQL file is copied into the container and the result is written to a
      file inside the container as well. Both steps go through docker's binary
      stream: piping Cyrillic through cmd.exe corrupts the bytes (PS 5.1
      writes the console codepage, not UTF-8).
    #>
    param([string]$Sql)

    $TmpFile = Join-Path $env:TEMP ("smoke-" + [guid]::NewGuid().ToString('N') + ".sql")
    $OutFile = Join-Path $env:TEMP ("smoke-out-" + [guid]::NewGuid().ToString('N') + ".txt")
    $Utf8 = New-Object System.Text.UTF8Encoding($false)
    [System.IO.File]::WriteAllText($TmpFile, $Sql, $Utf8)
    # docker writes progress to stderr; with ErrorActionPreference=Stop that would
    # abort the script, so stderr is silenced inside this function only.
    $PrevPref = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        docker compose cp $TmpFile db:/tmp/smoke.sql 2>&1 | Out-Null

        $Shell = "psql -U $DbUser -d $DbName -v ON_ERROR_STOP=1 -t -A -f /tmp/smoke.sql > /tmp/smoke_out.txt 2>&1"
        docker compose exec -T db sh -c $Shell 2>&1 | Out-Null
        $code = $LASTEXITCODE

        docker compose cp db:/tmp/smoke_out.txt $OutFile 2>&1 | Out-Null
        $text = ''
        if (Test-Path $OutFile) {
            $text = [System.IO.File]::ReadAllText($OutFile, $Utf8)
        }

        return [pscustomobject]@{
            Output = $text
            ExitCode = $code
        }
    }
    finally {
        $ErrorActionPreference = $PrevPref
        Remove-Item $TmpFile -Force -ErrorAction SilentlyContinue
        Remove-Item $OutFile -Force -ErrorAction SilentlyContinue
    }
}

function Assert-SqlOk {
    param([string]$Name, [string]$Sql)
    $r = Invoke-Sql $Sql
    if ($r.ExitCode -eq 0) {
        Write-Host "PASS  $Name"
    }
    else {
        $script:Failures++
        Write-Host "FAIL  $Name"
        Write-Host ($r.Output)
    }
}

function Assert-SqlFails {
    param([string]$Name, [string]$Sql, [string]$Expect = '')
    $r = Invoke-Sql $Sql
    if ($r.ExitCode -ne 0 -and ($Expect -eq '' -or $r.Output -match $Expect)) {
        Write-Host "PASS  $Name (rejected as expected)"
    }
    else {
        $script:Failures++
        Write-Host "FAIL  $Name - expected failure, got exit code $($r.ExitCode)"
        Write-Host ($r.Output)
    }
}

# --- Cyrillic test data built from char codes ---------------------------------
# Format since 19.11.2026: 2 digits, 2-3 CAPITALS, exactly 2 lowercase, 1 digit.
# Built from char codes because a UTF-8 .ps1 without BOM is parsed as cp1251 by
# PowerShell 5.1, which corrupts Cyrillic literals (project rule: keep .ps1
# ASCII, including comments and SQL inside here-strings).
#
# validGroup: 2 digits, 2 capitals, 2 lowercase, ONE trailing digit.
# The previous value 01-FIItt-01 (3 capitals, TWO trailing digits) is invalid
# since 19.11.2026 - the trailing digits are what broke it, not the letters.
$validGroup = "23-" + [char]0x0418 + [char]0x0421 + [char]0x0431 + [char]0x043E + "-1"
# lowerGroup: all lowercase, invalid
$lowerGroup = "23-" + [char]0x0438 + [char]0x0441 + [char]0x0431 + [char]0x043E + "-1"
# shortGroup: 4 capitals, no lowercase (the TIPP variant) - cancelled on
# 19.11.2026. The former "too short" case was 01-FItt-01 (2 capitals), which
# the NEW format now ACCEPTS; reusing it would turn a negative check into a
# passing no-op, which is worse than a failing test.
$shortGroup = "23-" + [char]0x0422 + [char]0x0418 + [char]0x041F + [char]0x041F + "-1"
# Dedicated group for the cascade test, so it does not touch attendance rows
$cascadeGroup = "09-" + [char]0x0426 + [char]0x0410 + [char]0x043A + [char]0x0446 + "-9"
# Group for the ABSENT / frame-key checks: lessons since 0003 belong to a group,
# and auto-close writes ABSENT rows for every active student of that group, so
# these checks need a group of their own that nothing else touches.
$absentGroup = "08-" + [char]0x0410 + [char]0x0411 + [char]0x0432 + [char]0x0433 + "-8"
# longGroup: letters are fine, but the trailing course number has TWO digits -
# invalid since 19.11.2026, and exactly what every pre-existing row looked
# like. Checked separately, otherwise a regression "\d" -> "\d{2}" passes
# unnoticed.
$longGroup = "23-" + [char]0x0418 + [char]0x0421 + [char]0x0431 + [char]0x043E + "-12"
# Valid photo object key: biometrics/<uuid4>.jpg (format enforced by CHECK).
$photoKey = "biometrics/" + [guid]::NewGuid().ToString().ToLower() + ".jpg"

Write-Host "=== StudentCV smoke tests ==="
Write-Host "valid group   : $validGroup"
Write-Host "invalid (low) : $lowerGroup"
Write-Host "invalid (4 up): $shortGroup"
Write-Host "invalid (2dig): $longGroup"
Write-Host ""

# --- 1. group_number CHECK ---------------------------------------------------
Assert-SqlOk "insert student with valid group number" @"
insert into students (full_name, group_number)
select 'Smoke Test Student', '$validGroup'
where not exists (
    select 1 from students where group_number = '$validGroup'
);
"@

Assert-SqlFails "reject lowercase group number" @"
insert into students (full_name, group_number)
select 'Smoke Bad Lower', '$lowerGroup'
where not exists (
    select 1 from students where group_number = '$lowerGroup'
);
"@ 'students_group_number_format'

Assert-SqlFails "reject group number with 4 capital letters, no lowercase" @"
insert into students (full_name, group_number)
select 'Smoke Bad Caps', '$shortGroup'
where not exists (
    select 1 from students where group_number = '$shortGroup'
);
"@ 'students_group_number_format'

Assert-SqlFails "reject group number with two trailing digits" @"
insert into students (full_name, group_number)
select 'Smoke Bad Digits', '$longGroup'
where not exists (
    select 1 from students where group_number = '$longGroup'
);
"@ 'students_group_number_format'

# --- 2. LATE requires delay_minutes -----------------------------------------
# The test creates its own lesson, so it does not depend on the seeds being loaded.
Assert-SqlOk "create test discipline and lesson" @"
-- Idempotent: since migration 0004 the pair (name, teacher_id) is unique, and
-- a second run without this guard would hit uq_disciplines_name_teacher_id.
-- The script must be re-runnable: it is the schema check a human relies on.
insert into disciplines (name, teacher_id)
select 'Smoke Discipline', (select id from teachers order by id limit 1)
where not exists (
    select 1 from disciplines d2
    where d2.name = 'Smoke Discipline'
      and d2.teacher_id = (select id from teachers order by id limit 1)
);

insert into lessons (discipline_id, group_number, lesson_date, start_time, end_time)
select d.id, '$validGroup', current_date + 60, time '08:30', time '10:00'
from disciplines d
where d.name = 'Smoke Discipline'
  and not exists (
      select 1 from lessons l
      where l.discipline_id = d.id
        and l.group_number = '$validGroup'
        and l.lesson_date = current_date + 60
        and l.start_time = time '08:30'
  );
"@

# Cleanup before the constraint checks: if the row already exists (previous
# run), an insert ... where not exists yields INSERT 0 0 - success without
# ever reaching the CHECK, which turns a regression into a false PASS.
Assert-SqlOk "clean attendance rows for the test pair" @"
delete from attendance_records ar
using students s, lessons l
where ar.student_id = s.id
  and ar.lesson_id = l.id
  and s.group_number = '$validGroup'
  and l.discipline_id = (select id from disciplines where name = 'Smoke Discipline' limit 1);
"@

Assert-SqlFails "reject LATE without delay_minutes" @"
insert into attendance_records (student_id, lesson_id, entry_time, status)
select s.id, l.id, now(), 'LATE'
from students s, lessons l
where s.group_number = '$validGroup'
  and l.discipline_id = (select id from disciplines where name = 'Smoke Discipline' limit 1)
  and not exists (
      select 1 from attendance_records
      where student_id = s.id and lesson_id = l.id
  );
"@ 'late_iff_delay_present'

Assert-SqlOk "accept LATE with delay_minutes" @"
insert into attendance_records (student_id, lesson_id, entry_time, status, delay_minutes)
select s.id, l.id, now(), 'LATE', 12
from students s, lessons l
where s.group_number = '$validGroup'
  and l.discipline_id = (select id from disciplines where name = 'Smoke Discipline' limit 1)
  and not exists (
      select 1 from attendance_records
      where student_id = s.id and lesson_id = l.id
  );
"@

# --- 3. UNIQUE (student_id, lesson_id) --------------------------------------
Assert-SqlFails "reject duplicate attendance for the same student and lesson" @"
insert into attendance_records (student_id, lesson_id, entry_time, status)
select s.id, l.id, now(), 'PRESENT'
from students s, lessons l
where s.group_number = '$validGroup'
  and l.discipline_id = (select id from disciplines where name = 'Smoke Discipline' limit 1)
  and exists (
      select 1 from attendance_records
      where student_id = s.id and lesson_id = l.id
  );
"@ 'uq_attendance_records_student_lesson'

# --- 4. ON DELETE CASCADE for student_photos ---------------------------------
Assert-SqlOk "insert student and photo for cascade test" @"
insert into students (full_name, group_number)
select 'Smoke Cascade Student', '$cascadeGroup'
where not exists (
    select 1 from students where group_number = '$cascadeGroup'
);

insert into student_photos (student_id, photo_url)
select id, '$photoKey'
from students
where group_number = '$cascadeGroup'
  and not exists (
      select 1 from student_photos where photo_url = '$photoKey'
  );
"@

Assert-SqlOk "delete student cascades to photos" @"
delete from students where group_number = '$cascadeGroup';
"@

$r = Invoke-Sql "select count(*) from student_photos where photo_url = '$photoKey';"
if ($r.Output.Trim() -eq '0') {
    Write-Host "PASS  photos removed together with the student"
}
else {
    $script:Failures++
    Write-Host "FAIL  photos were not cascaded"
}

# --- 5. lesson time CHECK ----------------------------------------------------
Assert-SqlFails "reject lesson with end_time <= start_time" @"
insert into lessons (discipline_id, group_number, lesson_date, start_time, end_time)
select d.id, '$validGroup', current_date + 90, time '10:00', time '09:00'
from disciplines d
where d.name = 'Smoke Discipline'
limit 1;
"@ 'end_after_start'

# --- 6. photo key format CHECK (0002) -----------------------------------------
# biometrics/<uuid4>.jpg passes, an arbitrary name must be rejected.
Assert-SqlFails "reject photo_url not matching key format" @"
insert into student_photos (student_id, photo_url)
select id, 'biometrics/not-a-uuid.jpg'
from students where group_number = '$validGroup' limit 1;
"@ 'photo_key_format'

Assert-SqlOk "accept photo_url with uuid4 key" @"
insert into student_photos (student_id, photo_url, content_hash)
select id, '$photoKey', repeat('a', 64)
from students where group_number = '$validGroup' limit 1;

delete from student_photos where photo_url = '$photoKey';
"@

# --- 7. ABSENT as a row, not as a missing row (0003) ---------------------------
# Checks below use their own group and a lesson 120 days ahead: the backend runs
# a scheduler that closes overdue lessons, so anything touching a past pair
# would change underneath the script while it is running.
#
# Every negative check deletes first. Without that an "insert ... where not
# exists" matching zero rows exits 0 without ever reaching the CHECK, which
# turns a real regression into a false PASS.

Assert-SqlOk "create lesson for the absent group" @"
insert into lessons (discipline_id, group_number, lesson_date, start_time, end_time)
select d.id, '$absentGroup', current_date + 120, time '08:30', time '10:00'
from disciplines d
where d.name = 'Smoke Discipline'
  and not exists (
      select 1 from lessons l
      where l.discipline_id = d.id
        and l.group_number = '$absentGroup'
        and l.lesson_date = current_date + 120
  );
"@

Assert-SqlOk "insert student into the absent group" @"
insert into students (full_name, group_number)
select 'Smoke Absent Student', '$absentGroup'
where not exists (
    select 1 from students where group_number = '$absentGroup'
);
"@

Assert-SqlOk "accept ABSENT row without entry_time" @"
delete from attendance_records ar using students s
where ar.student_id = s.id and s.group_number = '$absentGroup';

insert into attendance_records (student_id, lesson_id, entry_time, status)
select s.id, l.id, null, 'ABSENT'
from students s, lessons l
where s.group_number = '$absentGroup'
  and l.group_number = '$absentGroup'
  and l.lesson_date = current_date + 120;
"@

Assert-SqlFails "reject ABSENT row that carries entry_time" @"
delete from attendance_records ar using students s
where ar.student_id = s.id and s.group_number = '$absentGroup';

insert into attendance_records (student_id, lesson_id, entry_time, status)
select s.id, l.id, (current_date + 120) + time '09:00', 'ABSENT'
from students s, lessons l
where s.group_number = '$absentGroup'
  and l.group_number = '$absentGroup'
  and l.lesson_date = current_date + 120;
"@ 'ck_attendance_records_absent_iff_no_entry_time'

# --- 8. the frame key stored on the row (0003) ---------------------------------
Assert-SqlOk "accept PRESENT row with a frame key" @"
delete from attendance_records ar using students s
where ar.student_id = s.id and s.group_number = '$absentGroup';

insert into attendance_records (student_id, lesson_id, entry_time, status, frame_object_key)
select s.id, l.id, (current_date + 120) + time '08:35', 'PRESENT',
       'frames/' || l.id || '/' || gen_random_uuid() || '.jpg'
from students s, lessons l
where s.group_number = '$absentGroup'
  and l.group_number = '$absentGroup'
  and l.lesson_date = current_date + 120;
"@

Assert-SqlFails "reject a frame key outside frames/<lesson>/<uuid4>.jpg" @"
delete from attendance_records ar using students s
where ar.student_id = s.id and s.group_number = '$absentGroup';

insert into attendance_records (student_id, lesson_id, entry_time, status, frame_object_key)
select s.id, l.id, (current_date + 120) + time '08:35', 'PRESENT', 'frames/not-a-uuid.jpg'
from students s, lessons l
where s.group_number = '$absentGroup'
  and l.group_number = '$absentGroup'
  and l.lesson_date = current_date + 120;
"@ 'ck_attendance_records_frame_key_format'

# A trace belongs to a counted entry. This is what stops the auto-close from
# inventing a photo for a student who never came to the camera.
Assert-SqlFails "reject a frame key on a row without entry_time" @"
delete from attendance_records ar using students s
where ar.student_id = s.id and s.group_number = '$absentGroup';

insert into attendance_records (student_id, lesson_id, entry_time, status, frame_object_key)
select s.id, l.id, null, 'ABSENT',
       'frames/' || l.id || '/' || gen_random_uuid() || '.jpg'
from students s, lessons l
where s.group_number = '$absentGroup'
  and l.group_number = '$absentGroup'
  and l.lesson_date = current_date + 120;
"@ 'ck_attendance_records_frame_key_requires_entry'

# --- 9. lesson belongs to a group; the group is part of the slot key (0003) -----
Assert-SqlFails "reject a lesson whose group number has a bad format" @"
insert into lessons (discipline_id, group_number, lesson_date, start_time, end_time)
select d.id, '$lowerGroup', current_date + 121, time '08:30', time '10:00'
from disciplines d
where d.name = 'Smoke Discipline'
limit 1;
"@ 'ck_lessons_group_number_format'

# Two groups in one slot are exactly what the new key allows.
Assert-SqlOk "accept the same discipline and slot for another group" @"
delete from lessons
where group_number = '$cascadeGroup' and lesson_date = current_date + 120;

insert into lessons (discipline_id, group_number, lesson_date, start_time, end_time)
select d.id, '$cascadeGroup', current_date + 120, time '08:30', time '10:00'
from disciplines d
where d.name = 'Smoke Discipline'
limit 1;
"@

Assert-SqlFails "reject the same group twice in one slot" @"
insert into lessons (discipline_id, group_number, lesson_date, start_time, end_time)
select d.id, '$cascadeGroup', current_date + 120, time '08:30', time '10:00'
from disciplines d
where d.name = 'Smoke Discipline'
limit 1;
"@ 'uq_lessons_discipline_group_date_start'

# --- 10. unrecognised frames (0005) -------------------------------------------
# A separate table, because attendance_records cannot hold it: student_id is
# NOT NULL there, and inventing a student for "not recognised" is exactly the
# falsification the charter forbids. These checks guard the accuracy metric:
# without a stored denominator, "95%" cannot be verified at all.

# A real lesson is needed for the FK; reuse the absent-group lesson (+120).
Assert-SqlOk "accept an unrecognised detection" @"
delete from unknown_detections ud
  using lessons l where ud.lesson_id = l.id and l.group_number = '$absentGroup';

insert into unknown_detections (lesson_id, captured_at, frame_object_key, reason, confidence)
select l.id, (current_date + 120) + time '09:15',
       'frames/' || l.id || '/' || gen_random_uuid() || '.jpg',
       'no_match', 0.31
from lessons l where l.group_number = '$absentGroup' and l.lesson_date = current_date + 120;
"@

Assert-SqlFails "reject a reason outside the known list" @"
delete from unknown_detections ud
  using lessons l where ud.lesson_id = l.id and l.group_number = '$absentGroup';

insert into unknown_detections (lesson_id, captured_at, frame_object_key, reason, confidence)
select l.id, (current_date + 120) + time '09:16',
       'frames/' || l.id || '/' || gen_random_uuid() || '.jpg',
       'camera_offline', null
from lessons l where l.group_number = '$absentGroup' and l.lesson_date = current_date + 120;
"@ 'ck_unknown_detections_reason_known'

Assert-SqlFails "reject a frame key outside frames/<lesson>/<uuid4>.jpg" @"
delete from unknown_detections ud
  using lessons l where ud.lesson_id = l.id and l.group_number = '$absentGroup';

insert into unknown_detections (lesson_id, captured_at, frame_object_key, reason, confidence)
select l.id, (current_date + 120) + time '09:17', 'frames/not-a-uuid.jpg', 'no_match', null
from lessons l where l.group_number = '$absentGroup' and l.lesson_date = current_date + 120;
"@ 'ck_unknown_detections_frame_key_format'

# Confidence outside 0..1 is not a cosine, so a threshold cannot be tuned on it.
Assert-SqlFails "reject a confidence outside 0..1" @"
delete from unknown_detections ud
  using lessons l where ud.lesson_id = l.id and l.group_number = '$absentGroup';

insert into unknown_detections (lesson_id, captured_at, frame_object_key, reason, confidence)
select l.id, (current_date + 120) + time '09:18',
       'frames/' || l.id || '/' || gen_random_uuid() || '.jpg',
       'below_threshold', 1.4
from lessons l where l.group_number = '$absentGroup' and l.lesson_date = current_date + 120;
"@ 'ck_unknown_detections_confidence_normalized'

# Retrying the same frame after a network failure must not double the
# denominator of the accuracy metric.
Assert-SqlFails "reject the same frame twice for one lesson" @"
delete from unknown_detections ud
  using lessons l where ud.lesson_id = l.id and l.group_number = '$absentGroup';

-- The key must be valid per format: otherwise both inserts are rejected by
-- ck_unknown_detections_frame_key_format, and the "repeat is not a duplicate"
-- check would pass for the wrong reason. The uuid is fixed so rows collide.
insert into unknown_detections (lesson_id, captured_at, frame_object_key, reason, confidence)
select l.id, (current_date + 120) + time '09:19',
       'frames/' || l.id || '/00000000-0000-0000-0000-000000000001.jpg', 'no_match', null
from lessons l where l.group_number = '$absentGroup' and l.lesson_date = current_date + 120;

insert into unknown_detections (lesson_id, captured_at, frame_object_key, reason, confidence)
select l.id, (current_date + 120) + time '09:20',
       'frames/' || l.id || '/00000000-0000-0000-0000-000000000001.jpg', 'no_match', null
from lessons l where l.group_number = '$absentGroup' and l.lesson_date = current_date + 120;
"@ 'uq_unknown_detections_lesson_frame'

Write-Host ""
if ($script:Failures -eq 0) {
    Write-Host "ALL SMOKE TESTS PASSED"
    exit 0
}
else {
    Write-Host "$($script:Failures) SMOKE TEST(S) FAILED"
    exit 1
}
