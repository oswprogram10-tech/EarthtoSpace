	.file	"<string>"
	.section	.rodata.cst16,"aM",@progbits,16
	.p2align	4, 0x0
.LCPI0_0:
	.quad	0x7fffffffffffffff
	.quad	0x7fffffffffffffff
.LCPI0_26:
	.quad	0x8000000000000000
	.quad	0x8000000000000000
	.section	.rodata.cst8,"aM",@progbits,8
	.p2align	3, 0x0
.LCPI0_1:
	.quad	0x7ff8000000000000
.LCPI0_2:
	.quad	0x413921fb54442d18
.LCPI0_3:
	.quad	0x3fe45f306dc9c883
.LCPI0_4:
	.quad	0x4338000000000000
.LCPI0_5:
	.quad	0xc338000000000000
.LCPI0_6:
	.quad	0xbff921fb54400000
.LCPI0_7:
	.quad	0x3dd0b4611a626331
.LCPI0_8:
	.quad	0x3dd0b4611a600000
.LCPI0_9:
	.quad	0x3ba3198a2e037073
.LCPI0_10:
	.quad	0x3ba3198a2e000000
.LCPI0_11:
	.quad	0x397b839a252049c1
.LCPI0_12:
	.quad	0x3ec71de357b1fe7d
.LCPI0_13:
	.quad	0xbf2a01a019c161d5
.LCPI0_14:
	.quad	0x3f8111111110f8a6
.LCPI0_15:
	.quad	0x3de5d93a5acfd57c
.LCPI0_16:
	.quad	0xbe5ae5e68a2b9ceb
.LCPI0_17:
	.quad	0x3fe0000000000000
.LCPI0_18:
	.quad	0x3fc5555555555549
.LCPI0_19:
	.quad	0x3efa01a019cb1590
.LCPI0_20:
	.quad	0xbf56c16c16c15177
.LCPI0_21:
	.quad	0x3fa555555555554c
.LCPI0_22:
	.quad	0xbda8fae9be8838d4
.LCPI0_23:
	.quad	0x3e21ee9ebdb4b1c4
.LCPI0_24:
	.quad	0xbe927e4f809c52ad
.LCPI0_25:
	.quad	0x3ff0000000000000
	.section	.ltext,"axl",@progbits
	.globl	_ZN7detmath6_build12_3clocals_3e4dcosB2v1B40c8tJTIeFIjxB2IKSgI4CrvQClQZ6FcpCShpgEU0AEd
	.p2align	4
	.type	_ZN7detmath6_build12_3clocals_3e4dcosB2v1B40c8tJTIeFIjxB2IKSgI4CrvQClQZ6FcpCShpgEU0AEd,@function
_ZN7detmath6_build12_3clocals_3e4dcosB2v1B40c8tJTIeFIjxB2IKSgI4CrvQClQZ6FcpCShpgEU0AEd:
	movabsq	$.LCPI0_0, %rax
	movapd	(%rax), %xmm0
	andpd	%xmm2, %xmm0
	movabsq	$.LCPI0_2, %rax
	movsd	(%rax), %xmm1
	ucomisd	%xmm0, %xmm1
	jbe	.LBB0_1
	movabsq	$.LCPI0_3, %rax
	movsd	(%rax), %xmm3
	mulsd	%xmm2, %xmm3
	movabsq	$.LCPI0_4, %rax
	addsd	(%rax), %xmm3
	movabsq	$.LCPI0_5, %rax
	addsd	(%rax), %xmm3
	movabsq	$.LCPI0_6, %rax
	movsd	(%rax), %xmm0
	mulsd	%xmm3, %xmm0
	addsd	%xmm2, %xmm0
	movabsq	$.LCPI0_7, %rax
	movsd	(%rax), %xmm4
	mulsd	%xmm3, %xmm4
	movapd	%xmm0, %xmm1
	subsd	%xmm4, %xmm1
	movq	%xmm2, %rdx
	shrq	$52, %rdx
	andl	$2047, %edx
	movq	%xmm1, %rax
	shrq	$52, %rax
	andl	$2047, %eax
	movl	%edx, %r8d
	subl	%eax, %r8d
	movabsq	$.LJTI0_0, %rax
	cmpl	$16, %r8d
	jle	.LBB0_6
	movabsq	$.LCPI0_8, %r8
	movsd	(%r8), %xmm1
	mulsd	%xmm3, %xmm1
	movapd	%xmm0, %xmm2
	subsd	%xmm1, %xmm2
	movabsq	$.LCPI0_9, %r8
	movsd	(%r8), %xmm4
	mulsd	%xmm3, %xmm4
	subsd	%xmm2, %xmm0
	subsd	%xmm1, %xmm0
	subsd	%xmm0, %xmm4
	movapd	%xmm2, %xmm1
	subsd	%xmm4, %xmm1
	movq	%xmm1, %r8
	shrq	$52, %r8
	andl	$2047, %r8d
	subl	%r8d, %edx
	cmpl	$49, %edx
	jle	.LBB0_5
	movabsq	$.LCPI0_10, %rdx
	movsd	(%rdx), %xmm1
	mulsd	%xmm3, %xmm1
	movapd	%xmm2, %xmm0
	subsd	%xmm1, %xmm0
	movabsq	$.LCPI0_11, %rdx
	cvttsd2si	%xmm3, %r8
	mulsd	(%rdx), %xmm3
	subsd	%xmm0, %xmm2
	subsd	%xmm1, %xmm2
	subsd	%xmm2, %xmm3
	movapd	%xmm0, %xmm1
	subsd	%xmm3, %xmm1
	subsd	%xmm1, %xmm0
	subsd	%xmm3, %xmm0
	andl	$3, %r8d
	movapd	%xmm1, %xmm2
	mulsd	%xmm1, %xmm2
	movapd	%xmm2, %xmm3
	mulsd	%xmm2, %xmm3
	jmpq	*(%rax,%r8,8)
.LBB0_1:
	movabsq	$.LCPI0_1, %rax
	movsd	(%rax), %xmm1
	movsd	%xmm1, (%rcx)
	xorl	%eax, %eax
	retq
.LBB0_5:
	movapd	%xmm2, %xmm0
.LBB0_6:
	cvttsd2si	%xmm3, %rdx
	subsd	%xmm1, %xmm0
	subsd	%xmm4, %xmm0
	andl	$3, %edx
	movapd	%xmm1, %xmm2
	mulsd	%xmm1, %xmm2
	movapd	%xmm2, %xmm3
	mulsd	%xmm2, %xmm3
	jmpq	*(%rax,%rdx,8)
.LBB0_7:
	movabsq	$.LCPI0_19, %rax
	movsd	(%rax), %xmm4
	mulsd	%xmm2, %xmm4
	movabsq	$.LCPI0_20, %rax
	addsd	(%rax), %xmm4
	mulsd	%xmm2, %xmm4
	movabsq	$.LCPI0_21, %rax
	addsd	(%rax), %xmm4
	mulsd	%xmm1, %xmm0
	mulsd	%xmm2, %xmm4
	movabsq	$.LCPI0_22, %rax
	movsd	(%rax), %xmm1
	mulsd	%xmm2, %xmm1
	movabsq	$.LCPI0_23, %rax
	addsd	(%rax), %xmm1
	mulsd	%xmm2, %xmm1
	movabsq	$.LCPI0_24, %rax
	addsd	(%rax), %xmm1
	mulsd	%xmm3, %xmm3
	mulsd	%xmm3, %xmm1
	addsd	%xmm4, %xmm1
	movabsq	$.LCPI0_17, %rax
	movsd	(%rax), %xmm3
	mulsd	%xmm2, %xmm3
	movabsq	$.LCPI0_25, %rax
	movsd	(%rax), %xmm4
	movapd	%xmm4, %xmm5
	subsd	%xmm3, %xmm5
	subsd	%xmm5, %xmm4
	subsd	%xmm3, %xmm4
	mulsd	%xmm2, %xmm1
	subsd	%xmm0, %xmm1
	addsd	%xmm4, %xmm1
	addsd	%xmm5, %xmm1
	movsd	%xmm1, (%rcx)
	xorl	%eax, %eax
	retq
.LBB0_10:
	mulsd	%xmm1, %xmm0
	movabsq	$.LCPI0_19, %rax
	movsd	(%rax), %xmm4
	mulsd	%xmm2, %xmm4
	movabsq	$.LCPI0_20, %rax
	addsd	(%rax), %xmm4
	mulsd	%xmm2, %xmm4
	movabsq	$.LCPI0_21, %rax
	addsd	(%rax), %xmm4
	mulsd	%xmm2, %xmm4
	mulsd	%xmm3, %xmm3
	movabsq	$.LCPI0_22, %rax
	movsd	(%rax), %xmm1
	mulsd	%xmm2, %xmm1
	movabsq	$.LCPI0_23, %rax
	addsd	(%rax), %xmm1
	mulsd	%xmm2, %xmm1
	movabsq	$.LCPI0_24, %rax
	addsd	(%rax), %xmm1
	mulsd	%xmm3, %xmm1
	addsd	%xmm4, %xmm1
	movabsq	$.LCPI0_17, %rax
	movsd	(%rax), %xmm3
	mulsd	%xmm2, %xmm3
	movabsq	$.LCPI0_25, %rax
	movsd	(%rax), %xmm4
	movapd	%xmm4, %xmm5
	subsd	%xmm3, %xmm5
	subsd	%xmm5, %xmm4
	subsd	%xmm3, %xmm4
	mulsd	%xmm2, %xmm1
	subsd	%xmm0, %xmm1
	addsd	%xmm4, %xmm1
	addsd	%xmm5, %xmm1
	jmp	.LBB0_9
.LBB0_11:
	movabsq	$.LCPI0_12, %rax
	movsd	(%rax), %xmm4
	mulsd	%xmm2, %xmm4
	movabsq	$.LCPI0_13, %rax
	addsd	(%rax), %xmm4
	mulsd	%xmm2, %xmm4
	movabsq	$.LCPI0_14, %rax
	addsd	(%rax), %xmm4
	mulsd	%xmm2, %xmm3
	movabsq	$.LCPI0_15, %rax
	movsd	(%rax), %xmm5
	mulsd	%xmm2, %xmm5
	movabsq	$.LCPI0_16, %rax
	addsd	(%rax), %xmm5
	mulsd	%xmm3, %xmm5
	addsd	%xmm4, %xmm5
	movapd	%xmm1, %xmm3
	mulsd	%xmm2, %xmm3
	movabsq	$.LCPI0_17, %rax
	movsd	(%rax), %xmm4
	mulsd	%xmm0, %xmm4
	mulsd	%xmm3, %xmm5
	subsd	%xmm5, %xmm4
	mulsd	%xmm2, %xmm4
	subsd	%xmm0, %xmm4
	movabsq	$.LCPI0_18, %rax
	mulsd	(%rax), %xmm3
	addsd	%xmm4, %xmm3
	subsd	%xmm3, %xmm1
	movsd	%xmm1, (%rcx)
	xorl	%eax, %eax
	retq
.LBB0_8:
	movabsq	$.LCPI0_12, %rax
	movsd	(%rax), %xmm4
	mulsd	%xmm2, %xmm4
	movabsq	$.LCPI0_13, %rax
	addsd	(%rax), %xmm4
	mulsd	%xmm2, %xmm4
	movabsq	$.LCPI0_14, %rax
	addsd	(%rax), %xmm4
	movabsq	$.LCPI0_15, %rax
	movsd	(%rax), %xmm5
	mulsd	%xmm2, %xmm5
	movabsq	$.LCPI0_16, %rax
	addsd	(%rax), %xmm5
	mulsd	%xmm2, %xmm3
	mulsd	%xmm3, %xmm5
	addsd	%xmm4, %xmm5
	movapd	%xmm1, %xmm3
	mulsd	%xmm2, %xmm3
	movabsq	$.LCPI0_17, %rax
	movsd	(%rax), %xmm4
	mulsd	%xmm0, %xmm4
	mulsd	%xmm3, %xmm5
	subsd	%xmm5, %xmm4
	mulsd	%xmm2, %xmm4
	subsd	%xmm0, %xmm4
	movabsq	$.LCPI0_18, %rax
	mulsd	(%rax), %xmm3
	addsd	%xmm4, %xmm3
	subsd	%xmm3, %xmm1
.LBB0_9:
	movabsq	$.LCPI0_26, %rax
	xorpd	(%rax), %xmm1
	movsd	%xmm1, (%rcx)
	xorl	%eax, %eax
	retq
.Lfunc_end0:
	.size	_ZN7detmath6_build12_3clocals_3e4dcosB2v1B40c8tJTIeFIjxB2IKSgI4CrvQClQZ6FcpCShpgEU0AEd, .Lfunc_end0-_ZN7detmath6_build12_3clocals_3e4dcosB2v1B40c8tJTIeFIjxB2IKSgI4CrvQClQZ6FcpCShpgEU0AEd
	.section	.rodata,"a",@progbits
	.p2align	3, 0x0
.LJTI0_0:
	.quad	.LBB0_7
	.quad	.LBB0_8
	.quad	.LBB0_10
	.quad	.LBB0_11

	.section	.ltext,"axl",@progbits
	.globl	_ZN7cpython7detmath6_build12_3clocals_3e4dcosB2v1B40c8tJTIeFIjxB2IKSgI4CrvQClQZ6FcpCShpgEU0AEd
	.p2align	4
	.type	_ZN7cpython7detmath6_build12_3clocals_3e4dcosB2v1B40c8tJTIeFIjxB2IKSgI4CrvQClQZ6FcpCShpgEU0AEd,@function
_ZN7cpython7detmath6_build12_3clocals_3e4dcosB2v1B40c8tJTIeFIjxB2IKSgI4CrvQClQZ6FcpCShpgEU0AEd:
	.cfi_startproc
	pushq	%rsi
	.cfi_def_cfa_offset 16
	pushq	%rdi
	.cfi_def_cfa_offset 24
	subq	$88, %rsp
	movaps	%xmm6, 64(%rsp)
	.cfi_def_cfa_offset 112
	.cfi_offset %rdi, -24
	.cfi_offset %rsi, -16
	.cfi_offset %xmm6, -48
	movq	%rdx, %rcx
	leaq	56(%rsp), %rax
	movq	%rax, 32(%rsp)
	movabsq	$".const._build.<locals>.dcos", %rdx
	movabsq	$PyArg_UnpackTuple, %rax
	movl	$1, %r8d
	movl	$1, %r9d
	callq	*%rax
	testl	%eax, %eax
	je	.LBB1_1
	movabsq	$_ZN08NumbaEnv7detmath6_build12_3clocals_3e4dcosB2v1B40c8tJTIeFIjxB2IKSgI4CrvQClQZ6FcpCShpgEU0AEd, %rax
	cmpq	$0, (%rax)
	je	.LBB1_4
	movq	56(%rsp), %rcx
	movabsq	$PyNumber_Float, %rax
	callq	*%rax
	movq	%rax, %rsi
	movabsq	$PyFloat_AsDouble, %rax
	movq	%rsi, %rcx
	callq	*%rax
	movaps	%xmm0, %xmm6
	movabsq	$Py_DecRef, %rax
	movq	%rsi, %rcx
	callq	*%rax
	movabsq	$PyErr_Occurred, %rax
	callq	*%rax
	testq	%rax, %rax
	jne	.LBB1_1
	movabsq	$PyEval_SaveThread, %rax
	callq	*%rax
	movq	%rax, %rdi
	movq	$0, 48(%rsp)
	movabsq	$_ZN7detmath6_build12_3clocals_3e4dcosB2v1B40c8tJTIeFIjxB2IKSgI4CrvQClQZ6FcpCShpgEU0AEd, %rax
	leaq	48(%rsp), %rcx
	movaps	%xmm6, %xmm2
	callq	*%rax
	movl	%eax, %esi
	movsd	48(%rsp), %xmm6
	movabsq	$PyEval_RestoreThread, %rax
	movq	%rdi, %rcx
	callq	*%rax
	testl	%esi, %esi
	jne	.LBB1_8
	movabsq	$PyFloat_FromDouble, %rax
	movaps	%xmm6, %xmm0
	callq	*%rax
.LBB1_2:
	movaps	64(%rsp), %xmm6
	addq	$88, %rsp
	popq	%rdi
	popq	%rsi
	retq
.LBB1_8:
	jg	.LBB1_14
	cmpl	$-1, %esi
	je	.LBB1_1
	cmpl	$-3, %esi
	jne	.LBB1_12
	movabsq	$PyExc_StopIteration, %rcx
	movabsq	$PyErr_SetNone, %rax
	callq	*%rax
	jmp	.LBB1_1
.LBB1_4:
	movabsq	$PyExc_RuntimeError, %rcx
	movabsq	$".const.missing Environment: _ZN08NumbaEnv7detmath6_build12_3clocals_3e4dcosB2v1B40c8tJTIeFIjxB2IKSgI4CrvQClQZ6FcpCShpgEU0AEd", %rdx
	jmp	.LBB1_5
.LBB1_12:
	movabsq	$PyExc_SystemError, %rcx
	movabsq	$".const.unknown error when calling native function", %rdx
.LBB1_5:
	movabsq	$PyErr_SetString, %rax
	callq	*%rax
.LBB1_1:
	xorl	%eax, %eax
	jmp	.LBB1_2
.LBB1_14:
	movabsq	$PyErr_Clear, %rax
	callq	*%rax
.Lfunc_end1:
	.size	_ZN7cpython7detmath6_build12_3clocals_3e4dcosB2v1B40c8tJTIeFIjxB2IKSgI4CrvQClQZ6FcpCShpgEU0AEd, .Lfunc_end1-_ZN7cpython7detmath6_build12_3clocals_3e4dcosB2v1B40c8tJTIeFIjxB2IKSgI4CrvQClQZ6FcpCShpgEU0AEd
	.cfi_endproc

	.globl	cfunc._ZN7detmath6_build12_3clocals_3e4dcosB2v1B40c8tJTIeFIjxB2IKSgI4CrvQClQZ6FcpCShpgEU0AEd
	.p2align	4
	.type	cfunc._ZN7detmath6_build12_3clocals_3e4dcosB2v1B40c8tJTIeFIjxB2IKSgI4CrvQClQZ6FcpCShpgEU0AEd,@function
cfunc._ZN7detmath6_build12_3clocals_3e4dcosB2v1B40c8tJTIeFIjxB2IKSgI4CrvQClQZ6FcpCShpgEU0AEd:
	.cfi_startproc
	pushq	%rsi
	.cfi_def_cfa_offset 16
	subq	$64, %rsp
	movaps	%xmm6, 48(%rsp)
	.cfi_def_cfa_offset 80
	.cfi_offset %rsi, -16
	.cfi_offset %xmm6, -32
	movq	$0, 40(%rsp)
	movabsq	$_ZN7detmath6_build12_3clocals_3e4dcosB2v1B40c8tJTIeFIjxB2IKSgI4CrvQClQZ6FcpCShpgEU0AEd, %rax
	leaq	40(%rsp), %rcx
	movaps	%xmm0, %xmm2
	callq	*%rax
	movsd	40(%rsp), %xmm0
	movl	$0, 36(%rsp)
	testl	%eax, %eax
	jne	.LBB2_1
	movaps	48(%rsp), %xmm6
	addq	$64, %rsp
	popq	%rsi
	retq
.LBB2_1:
	movaps	%xmm0, %xmm6
	movabsq	$numba_gil_ensure, %rdx
	leaq	36(%rsp), %rcx
	movl	%eax, %esi
	callq	*%rdx
	testl	%esi, %esi
	jg	.LBB2_2
	movl	%esi, %eax
	cmpl	$-1, %esi
	je	.LBB2_4
	cmpl	$-3, %eax
	jne	.LBB2_3
	movabsq	$PyExc_StopIteration, %rcx
	movabsq	$PyErr_SetNone, %rax
	callq	*%rax
	jmp	.LBB2_4
.LBB2_3:
	movabsq	$PyExc_SystemError, %rcx
	movabsq	$".const.unknown error when calling native function.2", %rdx
	movabsq	$PyErr_SetString, %rax
	callq	*%rax
.LBB2_4:
	movabsq	$".const.<numba.core.cpu.CPUContext>", %rcx
	movabsq	$PyUnicode_FromString, %rax
	callq	*%rax
	movq	%rax, %rsi
	movabsq	$PyErr_WriteUnraisable, %rax
	movq	%rsi, %rcx
	callq	*%rax
	movabsq	$Py_DecRef, %rax
	movq	%rsi, %rcx
	callq	*%rax
	movabsq	$numba_gil_release, %rax
	leaq	36(%rsp), %rcx
	callq	*%rax
	movaps	%xmm6, %xmm0
	movaps	48(%rsp), %xmm6
	addq	$64, %rsp
	popq	%rsi
	retq
.LBB2_2:
	movabsq	$PyErr_Clear, %rax
	callq	*%rax
.Lfunc_end2:
	.size	cfunc._ZN7detmath6_build12_3clocals_3e4dcosB2v1B40c8tJTIeFIjxB2IKSgI4CrvQClQZ6FcpCShpgEU0AEd, .Lfunc_end2-cfunc._ZN7detmath6_build12_3clocals_3e4dcosB2v1B40c8tJTIeFIjxB2IKSgI4CrvQClQZ6FcpCShpgEU0AEd
	.cfi_endproc

	.type	".const._build.<locals>.dcos",@object
	.section	.lrodata,"al",@progbits
	.p2align	4, 0x0
".const._build.<locals>.dcos":
	.asciz	"_build.<locals>.dcos"
	.size	".const._build.<locals>.dcos", 21

	.type	_ZN08NumbaEnv7detmath6_build12_3clocals_3e4dcosB2v1B40c8tJTIeFIjxB2IKSgI4CrvQClQZ6FcpCShpgEU0AEd,@object
	.comm	_ZN08NumbaEnv7detmath6_build12_3clocals_3e4dcosB2v1B40c8tJTIeFIjxB2IKSgI4CrvQClQZ6FcpCShpgEU0AEd,8,8
	.type	".const.missing Environment: _ZN08NumbaEnv7detmath6_build12_3clocals_3e4dcosB2v1B40c8tJTIeFIjxB2IKSgI4CrvQClQZ6FcpCShpgEU0AEd",@object
	.p2align	4, 0x0
".const.missing Environment: _ZN08NumbaEnv7detmath6_build12_3clocals_3e4dcosB2v1B40c8tJTIeFIjxB2IKSgI4CrvQClQZ6FcpCShpgEU0AEd":
	.asciz	"missing Environment: _ZN08NumbaEnv7detmath6_build12_3clocals_3e4dcosB2v1B40c8tJTIeFIjxB2IKSgI4CrvQClQZ6FcpCShpgEU0AEd"
	.size	".const.missing Environment: _ZN08NumbaEnv7detmath6_build12_3clocals_3e4dcosB2v1B40c8tJTIeFIjxB2IKSgI4CrvQClQZ6FcpCShpgEU0AEd", 118

	.type	".const.unknown error when calling native function",@object
	.p2align	4, 0x0
".const.unknown error when calling native function":
	.asciz	"unknown error when calling native function"
	.size	".const.unknown error when calling native function", 43

	.type	".const.unknown error when calling native function.2",@object
	.p2align	4, 0x0
".const.unknown error when calling native function.2":
	.asciz	"unknown error when calling native function"
	.size	".const.unknown error when calling native function.2", 43

	.type	".const.<numba.core.cpu.CPUContext>",@object
	.p2align	4, 0x0
".const.<numba.core.cpu.CPUContext>":
	.asciz	"<numba.core.cpu.CPUContext>"
	.size	".const.<numba.core.cpu.CPUContext>", 28

	.type	_ZN08NumbaEnv7detmath6_build12_3clocals_3e8rem_pio2B2v2B40c8tJTIeFIjxB2IKSgI4CrvQClQZ6FcpCShpgEU0AEd,@object
	.comm	_ZN08NumbaEnv7detmath6_build12_3clocals_3e8rem_pio2B2v2B40c8tJTIeFIjxB2IKSgI4CrvQClQZ6FcpCShpgEU0AEd,8,8
	.type	_ZN08NumbaEnv5numba7cpython8builtins6ol_int12_3clocals_3e4implB2v3B42c8tJTIeFIjxB2IKSgI4CrvQClcaMQ5hEEUSJJgA_3dEd,@object
	.comm	_ZN08NumbaEnv5numba7cpython8builtins6ol_int12_3clocals_3e4implB2v3B42c8tJTIeFIjxB2IKSgI4CrvQClcaMQ5hEEUSJJgA_3dEd,8,8
	.type	_ZN08NumbaEnv7detmath6_build12_3clocals_3e4exp2B2v4B40c8tJTIeFIjxB2IKSgI4CrvQClQZ6FcpCShpgEU0AEd,@object
	.comm	_ZN08NumbaEnv7detmath6_build12_3clocals_3e4exp2B2v4B40c8tJTIeFIjxB2IKSgI4CrvQClQZ6FcpCShpgEU0AEd,8,8
	.type	_ZN08NumbaEnv5numba7cpython7numbers11scalar_view12_3clocals_3e4implB2v5B42c8tJTIeFIjxB2IKSgI4CrvQClcaMQ5hEEUSJJgA_3dEd16class_28int64_29,@object
	.comm	_ZN08NumbaEnv5numba7cpython7numbers11scalar_view12_3clocals_3e4implB2v5B42c8tJTIeFIjxB2IKSgI4CrvQClcaMQ5hEEUSJJgA_3dEd16class_28int64_29,8,8
	.type	_ZN08NumbaEnv7detmath6_k_cosB2v6B40c8tJTIeFIjxB2IKSgI4CrvQClQZ6FcpCShpgEU0AEdd,@object
	.comm	_ZN08NumbaEnv7detmath6_k_cosB2v6B40c8tJTIeFIjxB2IKSgI4CrvQClQZ6FcpCShpgEU0AEdd,8,8
	.type	_ZN08NumbaEnv7detmath6_k_sinB2v7B40c8tJTIeFIjxB2IKSgI4CrvQClQZ6FcpCShpgEU0AEdd,@object
	.comm	_ZN08NumbaEnv7detmath6_k_sinB2v7B40c8tJTIeFIjxB2IKSgI4CrvQClQZ6FcpCShpgEU0AEdd,8,8
	.section	".note.GNU-stack","",@progbits
