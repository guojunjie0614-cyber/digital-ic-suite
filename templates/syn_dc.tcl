# Synopsys Design Compiler front-end baseline template.
# Project-provided SDC and multi-corner library setups always take precedence.
#
# Required env:
#   DC_TOP          Top module name
#   DC_FILELIST     VCS-style RTL filelist (-f/+incdir+/+define+ supported)
#   DC_LIB_DB       Space-separated target .db library path(s)
#   DC_CLK_PERIOD   Clock period in library time units (typically ns)
#   DC_UNCERTAINTY  Setup/hold clock uncertainty
#   DC_OUT_LOAD     Output capacitive load
#
# Optional env:
#   DC_CLK_PORT          Clock port name (default: clk)
#   DC_IO_DELAY          Input/output external delay (default: 0.2 * DC_CLK_PERIOD)
#   DC_SDC_FILE          External SDC file (overrides default single-clock constraints)
#   DC_MACRO_DBS         Additional macro/SRAM .db files for link_library
#   DC_EXPECT_MACROS     Tcl list of reference globs and counts, e.g. "SRAM_* 6 ROM_* 1"
#   DC_SYNC_RESET_PORTS  Synchronous reset ports (timed normally; NEVER false-pathed!)
#   DC_ASYNC_RESET_PORTS Asynchronous reset input ports (cuts external port async assertion path ONLY)
#   DC_GATE_CLOCK        1 to enable ICG insertion via compile_ultra -gate_clock (default: 1)
#   DC_NO_AUTOUNGROUP    1 to keep hierarchy with -no_autoungroup (default: 1; set 0 for max PPA compaction)
#   DC_PREFLIGHT_ONLY    1 to stop after analyze/elaborate/link/SDC/check_timing/macro references (default: 0)
#   DC_ICG_STYLE_ARGS    Optional args passed to set_clock_gating_style (e.g.
#                        "-sequential_cell latch -positive_edge_logic {integrated} -control_point before -minimum_bitwidth 3 -max_fanout 64")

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

set TOP        [require_env DC_TOP]
set FILELIST   [require_env DC_FILELIST]
set LIB_DBS    [require_env DC_LIB_DB]
set MACRO_DBS  [env_or DC_MACRO_DBS ""]
set EXPECT_MACROS [env_or DC_EXPECT_MACROS ""]
set CLK_PORT   [env_or DC_CLK_PORT clk]
set CLK_PERIOD [require_env DC_CLK_PERIOD]
set UNCERT     [require_env DC_UNCERTAINTY]
set OUT_LOAD   [require_env DC_OUT_LOAD]
set IO_DELAY   [env_or DC_IO_DELAY [expr {0.2 * $CLK_PERIOD}]]
set SYNC_RSTS  [env_or DC_SYNC_RESET_PORTS ""]
set ASYNC_RSTS [env_or DC_ASYNC_RESET_PORTS ""]
set SDC_FILE        [env_or DC_SDC_FILE ""]
set GATE_CLK        [env_or DC_GATE_CLOCK 1]
set NO_AUTOUNGROUP  [env_or DC_NO_AUTOUNGROUP 1]
set PREFLIGHT_ONLY  [env_or DC_PREFLIGHT_ONLY 0]
set ICG_STYLE_ARGS  [env_or DC_ICG_STYLE_ARGS ""]

file mkdir work reports out
define_design_lib WORK -path ./work

# Record guidance for Formality LEC and SAIF RTL-to-gate name mapping.
set_svf out/${TOP}.svf
saif_map -start

set search_dirs [list .]
foreach db [concat $LIB_DBS $MACRO_DBS] {
  lappend search_dirs [file dirname $db]
}
set_app_var search_path [lsort -unique [concat $search_path $search_dirs]]
set_app_var target_library $LIB_DBS
set_app_var synthetic_library dw_foundation.sldb
set_app_var link_library [concat [list "*"] $LIB_DBS $MACRO_DBS [list dw_foundation.sldb]]

if {![file isfile $FILELIST]} {
  puts stderr "ERROR: DC_FILELIST not found: $FILELIST"
  exit 2
}

# Use -vcs "-f ..." so +incdir+, +define+, -f/-F, -y, and package order work natively.
if {![analyze -format sverilog -vcs "-f $FILELIST"]} {
  puts stderr "ERROR: RTL analyze failed"
  exit 1
}
if {![elaborate $TOP]} {
  puts stderr "ERROR: elaborate $TOP failed"
  exit 1
}
current_design $TOP
if {![link]} {
  puts stderr "ERROR: unresolved references during link"
  exit 1
}
uniquify

redirect reports/check_design_pre.rpt { check_design }
redirect reports/references_pre.rpt   { report_reference -hierarchy -nosplit }

if {$SDC_FILE ne ""} {
  if {![file isfile $SDC_FILE]} {
    puts stderr "ERROR: DC_SDC_FILE not found: $SDC_FILE"
    exit 2
  }
  source -echo -verbose $SDC_FILE
} else {
  create_clock -name $CLK_PORT -period $CLK_PERIOD [get_ports $CLK_PORT]
  set_clock_uncertainty $UNCERT [get_clocks $CLK_PORT]

  set non_data_ports [get_ports -quiet [concat [list $CLK_PORT] $SYNC_RSTS $ASYNC_RSTS]]
  set data_inputs [remove_from_collection [all_inputs] $non_data_ports]
  if {[sizeof_collection $data_inputs] > 0} {
    set_input_delay $IO_DELAY -clock $CLK_PORT $data_inputs
  }
  # Synchronous resets ARE timed against CLK_PORT; never slap set_false_path on sync resets.
  if {$SYNC_RSTS ne ""} {
    set sync_rst_col [get_ports -quiet $SYNC_RSTS]
    if {[sizeof_collection $sync_rst_col] > 0} {
      set_input_delay $IO_DELAY -clock $CLK_PORT $sync_rst_col
    }
  }
  # Only external raw asynchronous reset pad assertion may be cut if synchronized internally.
  if {$ASYNC_RSTS ne ""} {
    set async_rst_col [get_ports -quiet $ASYNC_RSTS]
    if {[sizeof_collection $async_rst_col] > 0} {
      set_false_path -from $async_rst_col
    }
  }
  if {[sizeof_collection [all_outputs]] > 0} {
    set_output_delay $IO_DELAY -clock $CLK_PORT [all_outputs]
    set_load $OUT_LOAD [all_outputs]
  }
}

if {[sizeof_collection [all_clocks]] == 0} {
  puts stderr "ERROR: no clocks defined for $TOP"
  exit 1
}
foreach {pattern expected} $EXPECT_MACROS {
  set actual [sizeof_collection [get_cells -quiet -hierarchical -filter "ref_name =~ $pattern"]]
  if {![string is integer -strict $expected] || $actual != $expected} {
    puts stderr "ERROR: $pattern expected $expected instances, found $actual"
    exit 1
  }
}

# Separate I/O paths from internal REG2REG paths so estimated IO budgets do not mask core timing.
set core_regs [all_registers -edge_triggered]
if {[sizeof_collection $core_regs] > 0} {
  group_path -name REG2REG -from $core_regs -to $core_regs -weight 2.0 -critical_range [expr {0.1 * $CLK_PERIOD}]
}
if {[sizeof_collection [all_inputs]] > 0 && [sizeof_collection $core_regs] > 0} {
  group_path -name IN2REG -from [all_inputs] -to $core_regs
}
if {[sizeof_collection $core_regs] > 0 && [sizeof_collection [all_outputs]] > 0} {
  group_path -name REG2OUT -from $core_regs -to [all_outputs]
}
if {[sizeof_collection [all_inputs]] > 0 && [sizeof_collection [all_outputs]] > 0} {
  group_path -name IN2OUT -from [all_inputs] -to [all_outputs]
}

redirect reports/check_timing_pre.rpt {
  check_timing
}

# Require actual timing checks before using this elaboration for optimization.
foreach path {reports/check_design_pre.rpt reports/check_timing_pre.rpt} {
  set fh [open $path r]
  set body [read $fh]
  close $fh
  if {[string trim $body] eq "" ||
      ($path eq "reports/check_timing_pre.rpt" && ![regexp {Checking '?unconstrained_endpoints} $body]) ||
      [regexp -nocase -line {^Error:|LINT-58\)|LINT-59\)|unable to resolve reference|[1-9][0-9]* (register/latch pins? with no clock|endpoints? which (are|is) not constrained|unconstrained endpoints?|combinational loops?)} $body]} {
    puts stderr "ERROR: design or timing setup failed, see $path"
    exit 1
  }
}

if {$PREFLIGHT_ONLY eq "1"} {
  puts "DC PREFLIGHT COMPLETE: $TOP (audit reports/check_design_pre.rpt, references_pre.rpt, check_timing_pre.rpt)"
  set_svf -off
  quit
}

if {$GATE_CLK eq "1" && $ICG_STYLE_ARGS ne ""} {
  eval [concat [list set_clock_gating_style] $ICG_STYLE_ARGS]
}

set compile_cmd [list compile_ultra]
if {$NO_AUTOUNGROUP eq "1"} {
  lappend compile_cmd -no_autoungroup
}
if {$GATE_CLK eq "1"} {
  lappend compile_cmd -gate_clock
}
if {![eval $compile_cmd]} {
  puts stderr "ERROR: compile_ultra failed"
  exit 1
}

redirect reports/check_design_post.rpt { check_design }
redirect reports/check_timing_post.rpt {
  check_timing
}
redirect reports/qor.rpt               { report_qor }
redirect reports/area.rpt              { report_area -hierarchy }
redirect reports/power.rpt             { report_power -hierarchy }
redirect reports/timing_setup.rpt      { report_timing -delay_type max -max_paths 20 -nets -transition_time -capacitance }
redirect reports/timing_hold.rpt       { report_timing -delay_type min -max_paths 20 -nets -transition_time -capacitance }
redirect reports/constraints.rpt       { report_constraint -all_violators }
redirect reports/references.rpt        { report_reference -hierarchy -nosplit }
if {$GATE_CLK eq "1"} {
  redirect reports/clock_gating.rpt    { report_clock_gating -gating_elements }
}
redirect reports/compile_options.rpt { report_compile_options }
if {[llength [info commands report_transformed_registers]]} {
  redirect reports/removed_flops.rpt { report_transformed_registers }
} else {
  puts "NOT_RUN: optional report_transformed_registers unavailable in this DC version"
}
redirect reports/latches.rpt {
  foreach_in_collection latch [all_registers -level_sensitive] {
    puts [get_object_name $latch]
  }
}

write -format verilog -hierarchy -output out/${TOP}_syn.v
write -format ddc     -hierarchy -output out/${TOP}_syn.ddc
write_sdc out/${TOP}_syn.sdc
set_svf -off
puts "DC_COMPILE_DONE $TOP"

quit
