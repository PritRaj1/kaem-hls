# Generate itstream (batch):
#   open FINN stitch .xpr
#   IP repo: sampler_hls
#   sources: kaem_bd + axis2uart.v
#   top: design_1_wrapper
#   constraints: board.xdc
#   synth -> impl -> bitstream
#
# Usage:
#   vivado -mode batch -source vivado/build_bit.tcl
#   vivado -mode batch -source vivado/build_bit.tcl -tclargs /path/to/finn_vivado_stitch_proj.xpr

set root [file normalize [file join [file dirname [info script]] ..]]
set xdc [file join $root vivado board.xdc]
set bd_file [file join $root vivado kaem_bd design_1 design_1.bd]
set wrapper_v [file join $root vivado kaem_bd design_1 hdl design_1_wrapper.v]
set axis2uart [file join $root vivado rtl axis2uart.v]
set sampler_repo [file join $root sampler_hls]
set coe [file join $root build lut_assets lut.coe]
set outdir [file join $root build bit]
set jobs 4

if {$argc >= 1} {
    set xpr [lindex $argv 0]
} else {
    set user {}
    if {[info exists env(USER)]} {set user $env(USER)}
    set pattern "/tmp/finn_dev_${user}/vivado_stitch_proj_*/finn_vivado_stitch_proj.xpr"
    set xs [glob -nocomplain $pattern]
    if {[llength $xs] == 0} {
        set xs [glob -nocomplain /tmp/finn_dev_*/vivado_stitch_proj_*/finn_vivado_stitch_proj.xpr]
    }
    if {[llength $xs] == 0} {
        error "No FINN stitch .xpr under /tmp/finn_dev_*/ — run: uv run python main.py"
    }
    set xpr [lindex [lsort -dictionary $xs] end]
}

foreach f [list $bd_file $axis2uart $xdc] {
    if {![file isfile $f]} {error "Missing required file: $f"}
}
if {![file isdirectory $sampler_repo]} {
    error "Missing sampler IP repo: $sampler_repo — run vitis-run sampler.tcl first"
}

puts "FINN stitch project (shell): $xpr"
puts "BD:                     $bd_file"
puts "Top:            design_1_wrapper"

open_project $xpr

# Source sampler_hls as IP
set_property ip_repo_paths [list $sampler_repo] [current_project]
update_ip_catalog -rebuild

# RTL + BD sources
add_files -norecurse $axis2uart
add_files -norecurse $bd_file

open_bd_design [get_files design_1.bd]
catch {upgrade_ip [get_ips] -quiet}

if {[file isfile $coe]} {
    puts "LUT COE present: $coe (confirm BRAM INIT in BD matches lut_sizes.h)"
} else {
    puts "WARNING: no $coe — BRAM may not match current LUT"
}

validate_bd_design
save_bd_design

# HDL wrapper + top
if {[file isfile $wrapper_v]} {
    add_files -norecurse $wrapper_v
} else {
    make_wrapper -files [get_files design_1.bd] -top
}
set_property top design_1_wrapper [current_fileset]
update_compile_order -fileset sources_1

# Board constraints (ports: clk_50MHz, reset_rtl_0, txd)
add_files -fileset constrs_1 $xdc
set_property used_in_synthesis true [get_files $xdc]
set_property used_in_implementation true [get_files $xdc]

puts "Top is now: [get_property top [current_fileset]]"

# Build
set_property strategy Flow_PerfOptimized_high [get_runs synth_1]
set_property strategy Performance_ExplorePostRoutePhysOpt [get_runs impl_1]

reset_run synth_1
launch_runs synth_1 -jobs $jobs
wait_on_run synth_1
if {[get_property PROGRESS [get_runs synth_1]] != "100%"} {
    error "synth_1 failed"
}

reset_run impl_1
launch_runs impl_1 -to_step write_bitstream -jobs $jobs
wait_on_run impl_1
if {[get_property PROGRESS [get_runs impl_1]] != "100%"} {
    error "impl_1 / write_bitstream failed — check DRC / top / XDC port names"
}

file mkdir $outdir
set rundir [get_property DIRECTORY [get_runs impl_1]]
set bitfiles [glob -nocomplain [file join $rundir *.bit]]
if {[llength $bitfiles] == 0} {
    error "No .bit under $rundir"
}

file copy -force [lindex $bitfiles 0] [file join $outdir kaem.bit]
puts "Bitstream -> [file join $outdir kaem.bit]"
close_project
