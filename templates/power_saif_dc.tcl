# Synopsys Design Compiler power analysis using mapped activity by default.
#
# Required env:
#   DC_DDC          Matching .ddc (RTL mode requires saif_map -start during synthesis)
#   DC_LIB_DB       Space-separated target .db library path(s)
#   POWER_CASE      Short workload label for output report filenames
#   POWER_SAIF      Input backward SAIF path
#   SAIF_INSTANCE   TB hierarchy path to DUT instance (e.g. tb_top/dut)
#
# Optional env:
#   DC_CORES        Positive per-session maximum requested cores (default: 1)
#   POWER_ACTIVITY  gls for mapped names (default), rtl for RTL name mapping
#   DC_MACRO_DBS    Additional macro/SRAM .db files for link_library
#   DC_SDC_FILE     External SDC file (re-applied if not already embedded)
#   POWER_RPT_DIR   Output directory (default: reports_power)

proc require_env {name} {
  if {![info exists ::env($name)] || [string trim $::env($name)] eq ""} {
    puts stderr "ERROR: $name is required"
    exit 2
  }
  return [string trim $::env($name)]
}

proc env_or {name default} {
  if {[info exists ::env($name)] && [string trim $::env($name)] ne ""} {
    return [string trim $::env($name)]
  }
  return $default
}

set DDC_FILE   [require_env DC_DDC]
set LIB_DBS    [require_env DC_LIB_DB]
set MACRO_DBS  [env_or DC_MACRO_DBS ""]
set SDC_FILE   [env_or DC_SDC_FILE ""]
set POWER_CASE [require_env POWER_CASE]
set POWER_SAIF [require_env POWER_SAIF]
set ACTIVITY   [env_or POWER_ACTIVITY gls]
if {$ACTIVITY ni {gls rtl}} {
  puts stderr "ERROR: POWER_ACTIVITY must be gls or rtl"
  exit 2
}
set INST_PATH  [require_env SAIF_INSTANCE]
set RPT_DIR    [env_or POWER_RPT_DIR reports_power]
set cores [env_or DC_CORES 1]
if {![string is integer -strict $cores] || $cores < 1} {
  puts stderr "ERROR: DC_CORES must be a positive integer"
  exit 2
}
set_host_options -max_cores $cores
puts "DC_REQUESTED_CORES $cores"

file mkdir $RPT_DIR

set search_dirs [list .]
foreach db [concat $LIB_DBS $MACRO_DBS] {
  lappend search_dirs [file dirname $db]
}
set_app_var search_path [lsort -unique [concat $search_path $search_dirs]]
set_app_var target_library $LIB_DBS
set_app_var link_library [concat [list "*"] $LIB_DBS $MACRO_DBS]

if {$ACTIVITY eq "rtl"} { saif_map -start }
if {![file isfile $DDC_FILE]} {
  puts stderr "ERROR: DC_DDC not found: $DDC_FILE"
  exit 2
}
if {![file isfile $POWER_SAIF]} {
  puts stderr "ERROR: POWER_SAIF not found: $POWER_SAIF"
  exit 2
}

read_ddc $DDC_FILE
if {![link]} {
  puts stderr "ERROR: unresolved references during link"
  exit 1
}
foreach {pattern expected} [env_or DC_EXPECT_MACROS ""] {
  set actual [sizeof_collection [get_cells -quiet -hierarchical -filter "ref_name =~ $pattern"]]
  if {![string is integer -strict $expected] || $actual != $expected} {
    puts stderr "ERROR: DDC $pattern expected $expected instances, found $actual"
    exit 1
  }
}
puts "POWER_INPUT case=$POWER_CASE mode=$ACTIVITY instance=$INST_PATH file=$POWER_SAIF"
if {[info exists ::env(POWER_SAIF_SHA256)]} {
  puts "ACTIVITY_SHA256 $::env(POWER_SAIF_SHA256)"
}
if {$SDC_FILE ne ""} {
  if {![file isfile $SDC_FILE]} {
    puts stderr "ERROR: DC_SDC_FILE not found: $SDC_FILE"
    exit 2
  }
  source -echo -verbose $SDC_FILE
}

reset_switching_activity

set read_cmd [list read_saif -input $POWER_SAIF -instance_name $INST_PATH]
if {$ACTIVITY eq "rtl"} { lappend read_cmd -auto_map_names }
redirect -tee $RPT_DIR/read_saif_${POWER_CASE}.rpt {
  set annotated [eval $read_cmd]
}
if {!$annotated} {
  puts stderr "ERROR: read_saif failed for $INST_PATH"
  exit 1
}
if {$ACTIVITY eq "rtl"} {
  redirect $RPT_DIR/saif_map_${POWER_CASE}.rpt {
    saif_map -report -rtl_summary -missing_rtl
  }
}
redirect -tee $RPT_DIR/report_saif_${POWER_CASE}.rpt {
  report_saif -hierarchy
}
redirect -tee $RPT_DIR/power_${POWER_CASE}.rpt {
  report_power -hierarchy -nosplit
}
redirect $RPT_DIR/power_groups_${POWER_CASE}.rpt {
  report_power -groups {memory black_box clock_network register sequential combinational}
}

puts "POWER_DONE $POWER_CASE ($ACTIVITY)"
quit
