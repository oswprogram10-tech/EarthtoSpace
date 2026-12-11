; ModuleID = '_build.<locals>.dcos'
source_filename = "<string>"
target datalayout = "e-m:e-p270:32:32-p271:32:32-p272:64:64-i64:64-i128:128-f80:128-n8:16:32:64-S128"
target triple = "x86_64-pc-windows-msvc"

@".const._build.<locals>.dcos" = internal constant [21 x i8] c"_build.<locals>.dcos\00"
@_ZN08NumbaEnv7detmath6_build12_3clocals_3e4dcosB2v8B62c8tJTIeFIjxB2IKSgI4CrvQClYb5wBbdC9XqICn1Wk1gKBbBVCMlH7CIJgA_3dEd = common local_unnamed_addr global ptr null
@".const.missing Environment: _ZN08NumbaEnv7detmath6_build12_3clocals_3e4dcosB2v8B62c8tJTIeFIjxB2IKSgI4CrvQClYb5wBbdC9XqICn1Wk1gKBbBVCMlH7CIJgA_3dEd" = internal constant [140 x i8] c"missing Environment: _ZN08NumbaEnv7detmath6_build12_3clocals_3e4dcosB2v8B62c8tJTIeFIjxB2IKSgI4CrvQClYb5wBbdC9XqICn1Wk1gKBbBVCMlH7CIJgA_3dEd\00"
@".const.unknown error when calling native function" = internal constant [43 x i8] c"unknown error when calling native function\00"
@".const.unknown error when calling native function.2" = internal constant [43 x i8] c"unknown error when calling native function\00"
@".const.<numba.core.cpu.CPUContext>" = internal constant [28 x i8] c"<numba.core.cpu.CPUContext>\00"
@_ZN08NumbaEnv7detmath6_build12_3clocals_3e8rem_pio2B2v9B62c8tJTIeFIjxB2IKSgI4CrvQClYb5wBbdC9XqICn1Wk1gKBbBVCMlH7CIJgA_3dEd = common local_unnamed_addr global ptr null
@_ZN08NumbaEnv5numba7cpython8builtins6ol_int12_3clocals_3e4implB3v10B60c8tJTIeFIjxB2IKSgI4CrvQClYb5wBbdC9XqICn1Wk1gKGLEM1QzMJzALE0AEd = common local_unnamed_addr global ptr null
@_ZN08NumbaEnv7detmath6_build12_3clocals_3e4exp2B3v11B62c8tJTIeFIjxB2IKSgI4CrvQClYb5wBbdC9XqICn1Wk1gKBbBVCMlH7CIJgA_3dEd = common local_unnamed_addr global ptr null
@PyExc_StopIteration = external global i8
@PyExc_SystemError = external global i8
@_ZN08NumbaEnv5numba7cpython7numbers11scalar_view12_3clocals_3e4implB3v12B60c8tJTIeFIjxB2IKSgI4CrvQClYb5wBbdC9XqICn1Wk1gKGLEM1QzMJzALE0AEd16class_28int64_29 = common local_unnamed_addr global ptr null
@_ZN08NumbaEnv7detmath6_k_cosB3v13B62c8tJTIeFIjxB2IKSgI4CrvQClYb5wBbdC9XqICn1Wk1gKBbBVCMlH7CIJgA_3dEdd = common local_unnamed_addr global ptr null
@_ZN08NumbaEnv7detmath6_k_sinB3v14B62c8tJTIeFIjxB2IKSgI4CrvQClYb5wBbdC9XqICn1Wk1gKBbBVCMlH7CIJgA_3dEdd = common local_unnamed_addr global ptr null
@PyExc_RuntimeError = external global i8

; Function Attrs: mustprogress nofree norecurse nosync nounwind willreturn memory(argmem: write)
define noundef range(i32 -1, -2) i32 @_ZN7detmath6_build12_3clocals_3e4dcosB2v8B62c8tJTIeFIjxB2IKSgI4CrvQClYb5wBbdC9XqICn1Wk1gKBbBVCMlH7CIJgA_3dEd(ptr noalias writeonly captures(none) %retptr, ptr noalias readnone captures(none) %excinfo, double %arg.x) local_unnamed_addr #0 {
B0:
  %.8 = tail call fast double @llvm.fabs.f64(double %arg.x)
  %.9 = fcmp fast olt double %.8, 0x413921FB54442D18
  br i1 %.9, label %B74, label %common.ret

common.ret:                                       ; preds = %B0, %B196.endif, %B176.endif, %B146.endif, %B118.endif
  %.25.i42.sink = phi double [ %.25.i42, %B196.endif ], [ %.174, %B176.endif ], [ %.135, %B146.endif ], [ %.28.i, %B118.endif ], [ 0x7FF8000000000000, %B0 ]
  store double %.25.i42.sink, ptr %retptr, align 8
  ret i32 0

B74:                                              ; preds = %B0
  %.43.i = fmul fast double %arg.x, 0x3DC544D800000000
  %.52.i = fmul fast double %arg.x, 0x3DC544DAF14A7430
  %.57.i = fmul fast double %arg.x, 0xBC978A53A1800000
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
  %.178.i = fmul fast double %arg.x, 0xBC978A53A1862D9F
  %.182.i = fmul fast double %arg.x, 0x39718418AC9F61BA
  br label %B74.endif

B174.endif.i:                                     ; preds = %B74
  %.139.i = fmul fast double %arg.x, 0xBC978A53A1862DA3
  %2 = bitcast double %.139.i to i64
  %.31.i.i = lshr i64 %2, 52
  %.32.i.i = and i64 %.31.i.i, 2047
  %.123.i = fmul fast double %arg.x, 0xBC978A3B4FF80000
  %.131.i = fmul fast double %arg.x, 0x3B98518E2DA2E893
  %.168.i = sub nsw i64 %.32.i2.i, %.32.i.i
  %.171.i = icmp sgt i64 %.168.i, 49
  br i1 %.171.i, label %B280.i, label %B74.endif

default.unreachable:                              ; preds = %B74.endif
  unreachable

B74.endif:                                        ; preds = %B174.endif.i, %B280.i, %B74
  %r.3.0.i = phi double [ %.178.i, %B280.i ], [ %.123.i, %B174.endif.i ], [ %.43.i, %B74 ]
  %w.5.0.i = phi double [ %.182.i, %B280.i ], [ %.131.i, %B174.endif.i ], [ %.52.i, %B74 ]
  %y0.3.0.i = phi double [ %.139.i, %B280.i ], [ %.139.i, %B174.endif.i ], [ %.57.i, %B74 ]
  %.5.i = fmul fast double %arg.x, 0x3FE45F306DC9C883
  %.5.i.i = fptosi double %.5.i to i64
  %3 = fadd fast double %w.5.0.i, %y0.3.0.i
  %.208.i = fsub fast double %r.3.0.i, %3
  %.57 = and i64 %.5.i.i, 3
  %.6.i = fmul fast double %y0.3.0.i, %y0.3.0.i
  switch i64 %.57, label %default.unreachable [
    i64 0, label %B118.endif
    i64 1, label %B146.endif
    i64 2, label %B176.endif
    i64 3, label %B196.endif
  ]

B118.endif:                                       ; preds = %B74.endif
  %.7.i = fmul fast double %.6.i, %.6.i
  %.8.i = fmul fast double %.6.i, 0x3EFA01A019CB1590
  %.9.i = fadd fast double %.8.i, 0xBF56C16C16C15177
  %.10.i = fmul fast double %.9.i, %.6.i
  %.11.i = fadd fast double %.10.i, 0x3FA555555555554C
  %.12.i = fmul fast double %.11.i, %.6.i
  %.13.i = fmul fast double %.7.i, %.7.i
  %.14.i = fmul fast double %.6.i, 0x3DA8FAE9BE8838D4
  %4 = fsub fast double 0x3E21EE9EBDB4B1C4, %.14.i
  %.16.i = fmul fast double %4, %.6.i
  %.17.i = fadd fast double %.16.i, 0xBE927E4F809C52AD
  %.18.i = fmul fast double %.13.i, %.17.i
  %.19.i = fadd fast double %.18.i, -5.000000e-01
  %reass.add.i = fadd fast double %.19.i, %.12.i
  %reass.mul.i = fmul fast double %reass.add.i, %.6.i
  %5 = fmul fast double %y0.3.0.i, %.208.i
  %.21.i = fsub fast double 1.000000e+00, %5
  %.28.i = fadd fast double %.21.i, %reass.mul.i
  br label %common.ret

B146.endif:                                       ; preds = %B74.endif
  %.13.i3 = fmul fast double %.6.i, 0x3DE5D93A5ACFD57C
  %.14.i4 = fadd fast double %.13.i3, 0xBE5AE5E68A2B9CEB
  %.15.i = fmul fast double %.14.i4, %.6.i
  %reass.add1.i = fadd fast double %.15.i, 0x3EC71DE357B1FE7D
  %reass.mul2.i = fmul fast double %reass.add1.i, %.6.i
  %reass.add.i5 = fadd fast double %reass.mul2.i, 0xBF2A01A019C161D5
  %reass.mul.i6 = fmul fast double %reass.add.i5, %.6.i
  %.16.i7 = fadd fast double %reass.mul.i6, 0x3F8111111110F8A6
  %.17.i8 = fmul fast double %.6.i, %y0.3.0.i
  %.18.i9 = fmul fast double %.208.i, 5.000000e-01
  %.19.i10 = fmul fast double %.16.i7, %.17.i8
  %.20.i = fsub fast double %.18.i9, %.19.i10
  %6 = fmul fast double %.20.i, %.6.i
  %7 = fadd fast double %y0.3.0.i, %.208.i
  %.23.i.neg = fmul fast double %.17.i8, 0x3FC5555555555549
  %.neg46 = fsub fast double %.23.i.neg, %7
  %.135 = fadd fast double %.neg46, %6
  br label %common.ret

B176.endif:                                       ; preds = %B74.endif
  %.7.i12 = fmul fast double %.6.i, %.6.i
  %.8.i13 = fmul fast double %.6.i, 0x3EFA01A019CB1590
  %.9.i14 = fadd fast double %.8.i13, 0xBF56C16C16C15177
  %.10.i15 = fmul fast double %.9.i14, %.6.i
  %.11.i16 = fadd fast double %.10.i15, 0x3FA555555555554C
  %.12.i17 = fmul fast double %.11.i16, %.6.i
  %.13.i18 = fmul fast double %.7.i12, %.7.i12
  %.14.i19 = fmul fast double %.6.i, 0x3DA8FAE9BE8838D4
  %8 = fsub fast double 0x3E21EE9EBDB4B1C4, %.14.i19
  %.16.i20 = fmul fast double %8, %.6.i
  %.17.i21 = fadd fast double %.16.i20, 0xBE927E4F809C52AD
  %.18.i22 = fmul fast double %.13.i18, %.17.i21
  %.19.i23 = fadd fast double %.18.i22, -5.000000e-01
  %reass.add.i24 = fadd fast double %.19.i23, %.12.i17
  %reass.mul.i25 = fmul fast double %reass.add.i24, %.6.i
  %9 = fmul fast double %y0.3.0.i, %.208.i
  %.21.i26 = fsub fast double 1.000000e+00, %9
  %.28.i27 = fadd fast double %.21.i26, %reass.mul.i25
  %.174 = fneg fast double %.28.i27
  br label %common.ret

B196.endif:                                       ; preds = %B74.endif
  %.13.i29 = fmul fast double %.6.i, 0x3DE5D93A5ACFD57C
  %.14.i30 = fadd fast double %.13.i29, 0xBE5AE5E68A2B9CEB
  %.15.i31 = fmul fast double %.14.i30, %.6.i
  %reass.add1.i32 = fadd fast double %.15.i31, 0x3EC71DE357B1FE7D
  %reass.mul2.i33 = fmul fast double %reass.add1.i32, %.6.i
  %reass.add.i34 = fadd fast double %reass.mul2.i33, 0xBF2A01A019C161D5
  %reass.mul.i35 = fmul fast double %reass.add.i34, %.6.i
  %.16.i36 = fadd fast double %reass.mul.i35, 0x3F8111111110F8A6
  %.17.i37 = fmul fast double %.6.i, %y0.3.0.i
  %.18.i38 = fmul fast double %.208.i, 5.000000e-01
  %.19.i39 = fmul fast double %.16.i36, %.17.i37
  %.20.i40 = fsub fast double %.18.i38, %.19.i39
  %.23.i41 = fmul fast double %.17.i37, 0xBFC5555555555549
  %10 = fadd fast double %.208.i, %y0.3.0.i
  %11 = fadd fast double %10, %.23.i41
  %12 = fmul fast double %.6.i, %.20.i40
  %.25.i42 = fsub fast double %11, %12
  br label %common.ret
}

; Function Attrs: mustprogress nocallback nocreateundeforpoison nofree nosync nounwind speculatable willreturn memory(none)
declare double @llvm.fabs.f64(double) #1

define ptr @_ZN7cpython7detmath6_build12_3clocals_3e4dcosB2v8B62c8tJTIeFIjxB2IKSgI4CrvQClYb5wBbdC9XqICn1Wk1gKBbBVCMlH7CIJgA_3dEd(ptr readnone captures(none) %py_closure, ptr %py_args, ptr readnone captures(none) %py_kws) local_unnamed_addr {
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
  %.11 = load ptr, ptr @_ZN08NumbaEnv7detmath6_build12_3clocals_3e4dcosB2v8B62c8tJTIeFIjxB2IKSgI4CrvQClYb5wBbdC9XqICn1Wk1gKBbBVCMlH7CIJgA_3dEd, align 8
  %.14 = icmp eq ptr %.11, null
  br i1 %.14, label %entry.endif.if, label %entry.endif.endif, !prof !0

entry.endif.if:                                   ; preds = %entry.endif
  call void @PyErr_SetString(ptr nonnull @PyExc_RuntimeError, ptr nonnull @".const.missing Environment: _ZN08NumbaEnv7detmath6_build12_3clocals_3e4dcosB2v8B62c8tJTIeFIjxB2IKSgI4CrvQClYb5wBbdC9XqICn1Wk1gKBbBVCMlH7CIJgA_3dEd")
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
  %.32 = call i32 @_ZN7detmath6_build12_3clocals_3e4dcosB2v8B62c8tJTIeFIjxB2IKSgI4CrvQClYb5wBbdC9XqICn1Wk1gKBbBVCMlH7CIJgA_3dEd(ptr nonnull %.28, ptr nonnull poison, double %.20) #2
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

define double @cfunc._ZN7detmath6_build12_3clocals_3e4dcosB2v8B62c8tJTIeFIjxB2IKSgI4CrvQClYb5wBbdC9XqICn1Wk1gKBbBVCMlH7CIJgA_3dEd(double %.1) local_unnamed_addr {
entry:
  %.3 = alloca double, align 8
  store double 0.000000e+00, ptr %.3, align 8
  %.7 = call i32 @_ZN7detmath6_build12_3clocals_3e4dcosB2v8B62c8tJTIeFIjxB2IKSgI4CrvQClYb5wBbdC9XqICn1Wk1gKBbBVCMlH7CIJgA_3dEd(ptr nonnull %.3, ptr nonnull poison, double %.1) #2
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
