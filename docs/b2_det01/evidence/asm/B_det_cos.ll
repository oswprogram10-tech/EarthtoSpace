; ModuleID = '_build.<locals>.dcos'
source_filename = "<string>"
target datalayout = "e-m:e-p270:32:32-p271:32:32-p272:64:64-i64:64-i128:128-f80:128-n8:16:32:64-S128"
target triple = "x86_64-pc-windows-msvc"

@".const._build.<locals>.dcos" = internal constant [21 x i8] c"_build.<locals>.dcos\00"
@_ZN08NumbaEnv7detmath6_build12_3clocals_3e4dcosB2v1B40c8tJTIeFIjxB2IKSgI4CrvQClQZ6FcpCShpgEU0AEd = common local_unnamed_addr global ptr null
@".const.missing Environment: _ZN08NumbaEnv7detmath6_build12_3clocals_3e4dcosB2v1B40c8tJTIeFIjxB2IKSgI4CrvQClQZ6FcpCShpgEU0AEd" = internal constant [118 x i8] c"missing Environment: _ZN08NumbaEnv7detmath6_build12_3clocals_3e4dcosB2v1B40c8tJTIeFIjxB2IKSgI4CrvQClQZ6FcpCShpgEU0AEd\00"
@".const.unknown error when calling native function" = internal constant [43 x i8] c"unknown error when calling native function\00"
@".const.unknown error when calling native function.2" = internal constant [43 x i8] c"unknown error when calling native function\00"
@".const.<numba.core.cpu.CPUContext>" = internal constant [28 x i8] c"<numba.core.cpu.CPUContext>\00"
@_ZN08NumbaEnv7detmath6_build12_3clocals_3e8rem_pio2B2v2B40c8tJTIeFIjxB2IKSgI4CrvQClQZ6FcpCShpgEU0AEd = common local_unnamed_addr global ptr null
@_ZN08NumbaEnv5numba7cpython8builtins6ol_int12_3clocals_3e4implB2v3B42c8tJTIeFIjxB2IKSgI4CrvQClcaMQ5hEEUSJJgA_3dEd = common local_unnamed_addr global ptr null
@_ZN08NumbaEnv7detmath6_build12_3clocals_3e4exp2B2v4B40c8tJTIeFIjxB2IKSgI4CrvQClQZ6FcpCShpgEU0AEd = common local_unnamed_addr global ptr null
@PyExc_StopIteration = external global i8
@PyExc_SystemError = external global i8
@_ZN08NumbaEnv5numba7cpython7numbers11scalar_view12_3clocals_3e4implB2v5B42c8tJTIeFIjxB2IKSgI4CrvQClcaMQ5hEEUSJJgA_3dEd16class_28int64_29 = common local_unnamed_addr global ptr null
@_ZN08NumbaEnv7detmath6_k_cosB2v6B40c8tJTIeFIjxB2IKSgI4CrvQClQZ6FcpCShpgEU0AEdd = common local_unnamed_addr global ptr null
@_ZN08NumbaEnv7detmath6_k_sinB2v7B40c8tJTIeFIjxB2IKSgI4CrvQClQZ6FcpCShpgEU0AEdd = common local_unnamed_addr global ptr null
@PyExc_RuntimeError = external global i8

; Function Attrs: mustprogress nofree norecurse nosync nounwind willreturn memory(argmem: write)
define noundef range(i32 -1, -2) i32 @_ZN7detmath6_build12_3clocals_3e4dcosB2v1B40c8tJTIeFIjxB2IKSgI4CrvQClQZ6FcpCShpgEU0AEd(ptr noalias writeonly captures(none) %retptr, ptr noalias readnone captures(none) %excinfo, double %arg.x) local_unnamed_addr #0 {
B0:
  %.8 = tail call double @llvm.fabs.f64(double %arg.x)
  %.9 = fcmp olt double %.8, 0x413921FB54442D18
  br i1 %.9, label %B74, label %common.ret

common.ret:                                       ; preds = %B0, %B196.endif, %B176.endif, %B146.endif, %B118.endif
  %.25.i62.sink = phi double [ %.25.i62, %B196.endif ], [ %.174, %B176.endif ], [ %.135, %B146.endif ], [ %.28.i, %B118.endif ], [ 0x7FF8000000000000, %B0 ]
  store double %.25.i62.sink, ptr %retptr, align 8
  ret i32 0

B74:                                              ; preds = %B0
  %.5.i = fmul double %arg.x, 0x3FE45F306DC9C883
  %.6.i = fadd double %.5.i, 0x4338000000000000
  %.7.i = fadd double %.6.i, 0xC338000000000000
  %.42.i = fmul double %.7.i, 0x3FF921FB54400000
  %.43.i = fsub double %arg.x, %.42.i
  %.52.i = fmul double %.7.i, 0x3DD0B4611A626331
  %.57.i = fsub double %.43.i, %.52.i
  %0 = bitcast double %arg.x to i64
  %.31.i1.i = lshr i64 %0, 52
  %.32.i2.i = and i64 %.31.i1.i, 2047
  %1 = bitcast double %.57.i to i64
  %.31.i3.i = lshr i64 %1, 52
  %.32.i4.i = and i64 %.31.i3.i, 2047
  %.115.i = sub nsw i64 %.32.i2.i, %.32.i4.i
  %.116.i = icmp sgt i64 %.115.i, 16
  br i1 %.116.i, label %B174.endif.i, label %B74.endif

B280.i:                                           ; preds = %B174.endif.i
  %.177.i = fmul double %.7.i, 0x3BA3198A2E000000
  %.178.i = fsub double %.123.i, %.177.i
  %.182.i = fmul double %.7.i, 0x397B839A252049C1
  %.185.i = fsub double %.123.i, %.178.i
  %.186.i = fsub double %.185.i, %.177.i
  %.187.i = fsub double %.182.i, %.186.i
  %.190.i = fsub double %.178.i, %.187.i
  br label %B74.endif

B174.endif.i:                                     ; preds = %B74
  %.122.i = fmul double %.7.i, 0x3DD0B4611A600000
  %.123.i = fsub double %.43.i, %.122.i
  %.131.i = fmul double %.7.i, 0x3BA3198A2E037073
  %.133.i = fsub double %.43.i, %.123.i
  %.134.i = fsub double %.133.i, %.122.i
  %.135.i = fsub double %.131.i, %.134.i
  %.139.i = fsub double %.123.i, %.135.i
  %2 = bitcast double %.139.i to i64
  %.31.i.i = lshr i64 %2, 52
  %.32.i.i = and i64 %.31.i.i, 2047
  %.168.i = sub nsw i64 %.32.i2.i, %.32.i.i
  %.171.i = icmp sgt i64 %.168.i, 49
  br i1 %.171.i, label %B280.i, label %B74.endif

default.unreachable:                              ; preds = %B74.endif
  unreachable

B74.endif:                                        ; preds = %B174.endif.i, %B280.i, %B74
  %r.3.0.i = phi double [ %.178.i, %B280.i ], [ %.123.i, %B174.endif.i ], [ %.43.i, %B74 ]
  %w.5.0.i = phi double [ %.187.i, %B280.i ], [ %.135.i, %B174.endif.i ], [ %.52.i, %B74 ]
  %y0.3.0.i = phi double [ %.190.i, %B280.i ], [ %.139.i, %B174.endif.i ], [ %.57.i, %B74 ]
  %.5.i.i = fptosi double %.7.i to i64
  %.204.i = fsub double %r.3.0.i, %y0.3.0.i
  %.208.i = fsub double %.204.i, %w.5.0.i
  %.57 = and i64 %.5.i.i, 3
  %.6.i2 = fmul double %y0.3.0.i, %y0.3.0.i
  %.7.i3 = fmul double %.6.i2, %.6.i2
  switch i64 %.57, label %default.unreachable [
    i64 0, label %B118.endif
    i64 1, label %B146.endif
    i64 2, label %B176.endif
    i64 3, label %B196.endif
  ]

B118.endif:                                       ; preds = %B74.endif
  %.8.i = fmul double %.6.i2, 0x3EFA01A019CB1590
  %.9.i = fadd double %.8.i, 0xBF56C16C16C15177
  %.10.i = fmul double %.6.i2, %.9.i
  %.11.i = fadd double %.10.i, 0x3FA555555555554C
  %.12.i = fmul double %.6.i2, %.11.i
  %.13.i = fmul double %.7.i3, %.7.i3
  %.14.i = fmul double %.6.i2, 0x3DA8FAE9BE8838D4
  %3 = fsub double 0x3E21EE9EBDB4B1C4, %.14.i
  %.16.i = fmul double %.6.i2, %3
  %.17.i = fadd double %.16.i, 0xBE927E4F809C52AD
  %.18.i = fmul double %.13.i, %.17.i
  %.19.i = fadd double %.12.i, %.18.i
  %.20.i = fmul double %.6.i2, 5.000000e-01
  %.21.i = fsub double 1.000000e+00, %.20.i
  %.22.i = fsub double 1.000000e+00, %.21.i
  %.23.i = fsub double %.22.i, %.20.i
  %.24.i = fmul double %.6.i2, %.19.i
  %.25.i = fmul double %y0.3.0.i, %.208.i
  %.26.i = fsub double %.24.i, %.25.i
  %.27.i = fadd double %.23.i, %.26.i
  %.28.i = fadd double %.21.i, %.27.i
  br label %common.ret

B146.endif:                                       ; preds = %B74.endif
  %.8.i6 = fmul double %.6.i2, 0x3EC71DE357B1FE7D
  %.9.i7 = fadd double %.8.i6, 0xBF2A01A019C161D5
  %.10.i8 = fmul double %.6.i2, %.9.i7
  %.11.i9 = fadd double %.10.i8, 0x3F8111111110F8A6
  %.12.i10 = fmul double %.6.i2, %.7.i3
  %.13.i11 = fmul double %.6.i2, 0x3DE5D93A5ACFD57C
  %.14.i12 = fadd double %.13.i11, 0xBE5AE5E68A2B9CEB
  %.15.i = fmul double %.12.i10, %.14.i12
  %.16.i13 = fadd double %.15.i, %.11.i9
  %.17.i14 = fmul double %y0.3.0.i, %.6.i2
  %.18.i15 = fmul double %.208.i, 5.000000e-01
  %.19.i16 = fmul double %.17.i14, %.16.i13
  %.20.i17 = fsub double %.18.i15, %.19.i16
  %.21.i18 = fmul double %.6.i2, %.20.i17
  %.22.i19 = fsub double %.21.i18, %.208.i
  %.23.i20 = fmul double %.17.i14, 0x3FC5555555555549
  %4 = fadd double %.23.i20, %.22.i19
  %.25.i21 = fsub double %y0.3.0.i, %4
  %.135 = fneg double %.25.i21
  br label %common.ret

B176.endif:                                       ; preds = %B74.endif
  %.8.i24 = fmul double %.6.i2, 0x3EFA01A019CB1590
  %.9.i25 = fadd double %.8.i24, 0xBF56C16C16C15177
  %.10.i26 = fmul double %.6.i2, %.9.i25
  %.11.i27 = fadd double %.10.i26, 0x3FA555555555554C
  %.12.i28 = fmul double %.6.i2, %.11.i27
  %.13.i29 = fmul double %.7.i3, %.7.i3
  %.14.i30 = fmul double %.6.i2, 0x3DA8FAE9BE8838D4
  %5 = fsub double 0x3E21EE9EBDB4B1C4, %.14.i30
  %.16.i31 = fmul double %.6.i2, %5
  %.17.i32 = fadd double %.16.i31, 0xBE927E4F809C52AD
  %.18.i33 = fmul double %.13.i29, %.17.i32
  %.19.i34 = fadd double %.12.i28, %.18.i33
  %.20.i35 = fmul double %.6.i2, 5.000000e-01
  %.21.i36 = fsub double 1.000000e+00, %.20.i35
  %.22.i37 = fsub double 1.000000e+00, %.21.i36
  %.23.i38 = fsub double %.22.i37, %.20.i35
  %.24.i39 = fmul double %.6.i2, %.19.i34
  %.25.i40 = fmul double %y0.3.0.i, %.208.i
  %.26.i41 = fsub double %.24.i39, %.25.i40
  %.27.i42 = fadd double %.23.i38, %.26.i41
  %.28.i43 = fadd double %.21.i36, %.27.i42
  %.174 = fneg double %.28.i43
  br label %common.ret

B196.endif:                                       ; preds = %B74.endif
  %.8.i46 = fmul double %.6.i2, 0x3EC71DE357B1FE7D
  %.9.i47 = fadd double %.8.i46, 0xBF2A01A019C161D5
  %.10.i48 = fmul double %.6.i2, %.9.i47
  %.11.i49 = fadd double %.10.i48, 0x3F8111111110F8A6
  %.12.i50 = fmul double %.6.i2, %.7.i3
  %.13.i51 = fmul double %.6.i2, 0x3DE5D93A5ACFD57C
  %.14.i52 = fadd double %.13.i51, 0xBE5AE5E68A2B9CEB
  %.15.i53 = fmul double %.12.i50, %.14.i52
  %.16.i54 = fadd double %.15.i53, %.11.i49
  %.17.i55 = fmul double %y0.3.0.i, %.6.i2
  %.18.i56 = fmul double %.208.i, 5.000000e-01
  %.19.i57 = fmul double %.17.i55, %.16.i54
  %.20.i58 = fsub double %.18.i56, %.19.i57
  %.21.i59 = fmul double %.6.i2, %.20.i58
  %.22.i60 = fsub double %.21.i59, %.208.i
  %.23.i61 = fmul double %.17.i55, 0x3FC5555555555549
  %6 = fadd double %.23.i61, %.22.i60
  %.25.i62 = fsub double %y0.3.0.i, %6
  br label %common.ret
}

; Function Attrs: mustprogress nocallback nocreateundeforpoison nofree nosync nounwind speculatable willreturn memory(none)
declare double @llvm.fabs.f64(double) #1

define ptr @_ZN7cpython7detmath6_build12_3clocals_3e4dcosB2v1B40c8tJTIeFIjxB2IKSgI4CrvQClQZ6FcpCShpgEU0AEd(ptr readnone captures(none) %py_closure, ptr %py_args, ptr readnone captures(none) %py_kws) local_unnamed_addr {
entry:
  %.5 = alloca ptr, align 8
  %.6 = call i32 (ptr, ptr, i64, i64, ...) @PyArg_UnpackTuple(ptr %py_args, ptr nonnull @".const._build.<locals>.dcos", i64 1, i64 1, ptr nonnull %.5)
  %.7 = icmp eq i32 %.6, 0
  %.28 = alloca double, align 8
  br i1 %.7, label %common.ret, label %entry.endif, !prof !0

common.ret:                                       ; preds = %entry.endif.endif.endif.endif.endif, %entry.endif.endif.endif.endif.endif.if, %entry.endif.endif.endif.endif.endif.endif.endif, %entry.endif.endif, %entry, %entry.endif.endif.endif.if.endif, %entry.endif.if
  %common.ret.op = phi ptr [ null, %entry.endif.endif.endif.endif.endif.endif.endif ], [ null, %entry ], [ null, %entry.endif.if ], [ null, %entry.endif.endif.endif.endif.endif.if ], [ %.48, %entry.endif.endif.endif.if.endif ], [ null, %entry.endif.endif ], [ null, %entry.endif.endif.endif.endif.endif ]
  ret ptr %common.ret.op

entry.endif:                                      ; preds = %entry
  %.11 = load ptr, ptr @_ZN08NumbaEnv7detmath6_build12_3clocals_3e4dcosB2v1B40c8tJTIeFIjxB2IKSgI4CrvQClQZ6FcpCShpgEU0AEd, align 8
  %.14 = icmp eq ptr %.11, null
  br i1 %.14, label %entry.endif.if, label %entry.endif.endif, !prof !0

entry.endif.if:                                   ; preds = %entry.endif
  call void @PyErr_SetString(ptr nonnull @PyExc_RuntimeError, ptr nonnull @".const.missing Environment: _ZN08NumbaEnv7detmath6_build12_3clocals_3e4dcosB2v1B40c8tJTIeFIjxB2IKSgI4CrvQClQZ6FcpCShpgEU0AEd")
  br label %common.ret

entry.endif.endif:                                ; preds = %entry.endif
  %.18 = load ptr, ptr %.5, align 8
  %.19 = call ptr @PyNumber_Float(ptr %.18)
  %.20 = call double @PyFloat_AsDouble(ptr %.19)
  call void @Py_DecRef(ptr %.19)
  %.22 = call ptr @PyErr_Occurred()
  %.23.not = icmp eq ptr %.22, null
  br i1 %.23.not, label %entry.endif.endif.endif, label %common.ret, !prof !1

entry.endif.endif.endif:                          ; preds = %entry.endif.endif
  %.27 = call ptr @PyEval_SaveThread()
  store double 0.000000e+00, ptr %.28, align 8
  %.32 = call i32 @_ZN7detmath6_build12_3clocals_3e4dcosB2v1B40c8tJTIeFIjxB2IKSgI4CrvQClQZ6FcpCShpgEU0AEd(ptr nonnull %.28, ptr nonnull poison, double %.20) #2
  %.42 = load double, ptr %.28, align 8
  call void @PyEval_RestoreThread(ptr %.27)
  %cond = icmp eq i32 %.32, 0
  br i1 %cond, label %entry.endif.endif.endif.if.endif, label %entry.endif.endif.endif.endif, !prof !2

entry.endif.endif.endif.endif:                    ; preds = %entry.endif.endif.endif
  %.40 = icmp sgt i32 %.32, 0
  br i1 %.40, label %entry.endif.endif.endif.endif.if, label %entry.endif.endif.endif.endif.endif

entry.endif.endif.endif.if.endif:                 ; preds = %entry.endif.endif.endif
  %.48 = call ptr @PyFloat_FromDouble(double %.42)
  br label %common.ret

entry.endif.endif.endif.endif.if:                 ; preds = %entry.endif.endif.endif.endif
  call void @PyErr_Clear()
  unreachable

entry.endif.endif.endif.endif.endif:              ; preds = %entry.endif.endif.endif.endif
  switch i32 %.32, label %entry.endif.endif.endif.endif.endif.endif.endif [
    i32 -3, label %entry.endif.endif.endif.endif.endif.if
    i32 -1, label %common.ret
  ]

entry.endif.endif.endif.endif.endif.if:           ; preds = %entry.endif.endif.endif.endif.endif
  call void @PyErr_SetNone(ptr nonnull @PyExc_StopIteration)
  br label %common.ret

entry.endif.endif.endif.endif.endif.endif.endif:  ; preds = %entry.endif.endif.endif.endif.endif
  call void @PyErr_SetString(ptr nonnull @PyExc_SystemError, ptr nonnull @".const.unknown error when calling native function")
  br label %common.ret
}

declare i32 @PyArg_UnpackTuple(ptr, ptr, i64, i64, ...) local_unnamed_addr

declare void @PyErr_SetString(ptr, ptr) local_unnamed_addr

declare ptr @PyNumber_Float(ptr) local_unnamed_addr

declare double @PyFloat_AsDouble(ptr) local_unnamed_addr

declare void @Py_DecRef(ptr) local_unnamed_addr

declare ptr @PyErr_Occurred() local_unnamed_addr

declare ptr @PyEval_SaveThread() local_unnamed_addr

declare void @PyEval_RestoreThread(ptr) local_unnamed_addr

declare ptr @PyFloat_FromDouble(double) local_unnamed_addr

declare void @PyErr_Clear() local_unnamed_addr

declare void @PyErr_SetNone(ptr) local_unnamed_addr

define double @cfunc._ZN7detmath6_build12_3clocals_3e4dcosB2v1B40c8tJTIeFIjxB2IKSgI4CrvQClQZ6FcpCShpgEU0AEd(double %.1) local_unnamed_addr {
entry:
  %.3 = alloca double, align 8
  store double 0.000000e+00, ptr %.3, align 8
  %.7 = call i32 @_ZN7detmath6_build12_3clocals_3e4dcosB2v1B40c8tJTIeFIjxB2IKSgI4CrvQClQZ6FcpCShpgEU0AEd(ptr nonnull %.3, ptr nonnull poison, double %.1) #2
  %.17 = load double, ptr %.3, align 8
  %.19 = alloca i32, align 4
  store i32 0, ptr %.19, align 4
  %cond = icmp eq i32 %.7, 0
  br i1 %cond, label %common.ret, label %entry.if, !prof !2

entry.if:                                         ; preds = %entry
  %.15 = icmp sgt i32 %.7, 0
  call void @numba_gil_ensure(ptr nonnull %.19)
  br i1 %.15, label %entry.if.if, label %entry.if.endif

common.ret:                                       ; preds = %entry, %.22
  ret double %.17

.22:                                              ; preds = %entry.if.endif, %entry.if.endif.endif.endif, %entry.if.endif.if
  %.70 = call ptr @PyUnicode_FromString(ptr nonnull @".const.<numba.core.cpu.CPUContext>")
  call void @PyErr_WriteUnraisable(ptr %.70)
  call void @Py_DecRef(ptr %.70)
  call void @numba_gil_release(ptr nonnull %.19)
  br label %common.ret

entry.if.if:                                      ; preds = %entry.if
  call void @PyErr_Clear()
  unreachable

entry.if.endif:                                   ; preds = %entry.if
  switch i32 %.7, label %entry.if.endif.endif.endif [
    i32 -3, label %entry.if.endif.if
    i32 -1, label %.22
  ]

entry.if.endif.if:                                ; preds = %entry.if.endif
  call void @PyErr_SetNone(ptr nonnull @PyExc_StopIteration)
  br label %.22

entry.if.endif.endif.endif:                       ; preds = %entry.if.endif
  call void @PyErr_SetString(ptr nonnull @PyExc_SystemError, ptr nonnull @".const.unknown error when calling native function.2")
  br label %.22
}

declare void @numba_gil_ensure(ptr) local_unnamed_addr

declare ptr @PyUnicode_FromString(ptr) local_unnamed_addr

declare void @PyErr_WriteUnraisable(ptr) local_unnamed_addr

declare void @numba_gil_release(ptr) local_unnamed_addr

attributes #0 = { mustprogress nofree norecurse nosync nounwind willreturn memory(argmem: write) }
attributes #1 = { mustprogress nocallback nocreateundeforpoison nofree nosync nounwind speculatable willreturn memory(none) }
attributes #2 = { noinline }

!0 = !{!"branch_weights", i32 1, i32 99}
!1 = !{!"branch_weights", i32 99, i32 1}
!2 = !{!"branch_weights", i32 49, i32 1}
