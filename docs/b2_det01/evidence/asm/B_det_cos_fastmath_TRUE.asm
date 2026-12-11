	.file	"<string>"
	.section	.rodata.cst16,"aM",@progbits,16
	.p2align	4, 0x0
.LCPI0_0:
	.quad	0x7fffffffffffffff
	.quad	0x7fffffffffffffff
	.section	.rodata.cst8,"aM",@progbits,8
	.p2align	3, 0x0
.LCPI0_1:
	.quad	0x7ff8000000000000
.LCPI0_2:
	.quad	0x413921fb54442d18
.LCPI0_3:
	.quad	0x3dc544d800000000
.LCPI0_4:
	.quad	0x3dc544daf14a7430
.LCPI0_5:
	.quad	0xbc978a53a1800000
.LCPI0_6:
	.quad	0xbc978a53a1862da3
.LCPI0_7:
	.quad	0xbc978a3b4ff80000
.LCPI0_8:
	.quad	0x3b98518e2da2e893
.LCPI0_9:
	.quad	0xbc978a53a1862d9f
.LCPI0_10:
	.quad	0x39718418ac9f61ba
.LCPI0_11:
	.quad	0x3fe45f306dc9c883
.LCPI0_12:
	.quad	0x3de5d93a5acfd57c
.LCPI0_13:
	.quad	0xbe5ae5e68a2b9ceb
.LCPI0_14:
	.quad	0x3ec71de357b1fe7d
.LCPI0_15:
	.quad	0xbf2a01a019c161d5
.LCPI0_16:
	.quad	0x3f8111111110f8a6
.LCPI0_17:
	.quad	0xbfe0000000000000
.LCPI0_18:
	.quad	0xbfc5555555555549
.LCPI0_19:
	.quad	0xbefa01a019cb1590
.LCPI0_20:
	.quad	0x3f56c16c16c15177
.LCPI0_21:
	.quad	0xbfa555555555554c
.LCPI0_22:
	.quad	0x3da8fae9be8838d4
.LCPI0_23:
	.quad	0xbe21ee9ebdb4b1c4
.LCPI0_24:
	.quad	0x3e927e4f809c52ad
.LCPI0_25:
	.quad	0x3fe0000000000000
.LCPI0_26:
	.quad	0xbff0000000000000
.LCPI0_27:
	.quad	0xbde5d93a5acfd57c
.LCPI0_28:
	.quad	0x3e5ae5e68a2b9ceb
.LCPI0_29:
	.quad	0xbec71de357b1fe7d
.LCPI0_30:
	.quad	0x3f2a01a019c161d5
.LCPI0_31:
	.quad	0xbf8111111110f8a6
.LCPI0_32:
	.quad	0x3fc5555555555549
.LCPI0_33:
	.quad	0x3efa01a019cb1590
.LCPI0_34:
	.quad	0xbf56c16c16c15177
.LCPI0_35:
	.quad	0x3fa555555555554c
.LCPI0_36:
	.quad	0xbda8fae9be8838d4
.LCPI0_37:
	.quad	0x3e21ee9ebdb4b1c4
.LCPI0_38:
	.quad	0xbe927e4f809c52ad
.LCPI0_39:
	.quad	0x3ff0000000000000
	.section	.ltext,"axl",@progbits
	.globl	_ZN7detmath6_build12_3clocals_3e4dcosB2v8B62c8tJTIeFIjxB2IKSgI4CrvQClYb5wBbdC9XqICn1Wk1gKBbBVCMlH7CIJgA_3dEd
	.p2align	4
	.type	_ZN7detmath6_build12_3clocals_3e4dcosB2v8B62c8tJTIeFIjxB2IKSgI4CrvQClYb5wBbdC9XqICn1Wk1gKBbBVCMlH7CIJgA_3dEd,@function
_ZN7detmath6_build12_3clocals_3e4dcosB2v8B62c8tJTIeFIjxB2IKSgI4CrvQClYb5wBbdC9XqICn1Wk1gKBbBVCMlH7CIJgA_3dEd:
	movabsq	$.LCPI0_0, %rax
	movabsq	$.LCPI0_2, %rdx
	vandpd	(%rax), %xmm2, %xmm0
	vucomisd	(%rdx), %xmm0
	jae	.LBB0_1
	movabsq	$.LCPI0_5, %rax
	movl	$2868, %edx
	vmulsd	(%rax), %xmm2, %xmm0
	vmovq	%xmm2, %rax
	bextrq	%rdx, %rax, %r8
	movabsq	$.LCPI0_11, %rdx
	movl	%r8d, %r9d
	vmovq	%xmm0, %rax
	shrq	$52, %rax
	andl	$2047, %eax
	subl	%eax, %r9d
	movabsq	$.LJTI0_0, %rax
	cmpl	$16, %r9d
	jle	.LBB0_4
	movabsq	$.LCPI0_6, %r9
	vmulsd	(%r9), %xmm2, %xmm0
	vmovq	%xmm0, %r9
	shrq	$52, %r9
	andl	$2047, %r9d
	subl	%r9d, %r8d
	cmpl	$49, %r8d
	jle	.LBB0_7
	movabsq	$.LCPI0_9, %r8
	movabsq	$.LCPI0_10, %r9
	vmulsd	(%r8), %xmm2, %xmm1
	vmulsd	(%r9), %xmm2, %xmm3
	vmulsd	(%rdx), %xmm2, %xmm2
	vcvttsd2si	%xmm2, %rdx
	vaddsd	%xmm0, %xmm3, %xmm2
	andl	$3, %edx
	vsubsd	%xmm2, %xmm1, %xmm1
	vmulsd	%xmm0, %xmm0, %xmm2
	jmpq	*(%rax,%rdx,8)
.LBB0_1:
	movabsq	$.LCPI0_1, %rax
	vmovsd	(%rax), %xmm1
	xorl	%eax, %eax
	vmovsd	%xmm1, (%rcx)
	retq
.LBB0_4:
	movabsq	$.LCPI0_3, %r8
	vmulsd	(%r8), %xmm2, %xmm1
	movabsq	$.LCPI0_4, %r8
	jmp	.LBB0_8
.LBB0_7:
	movabsq	$.LCPI0_7, %r8
	vmulsd	(%r8), %xmm2, %xmm1
	movabsq	$.LCPI0_8, %r8
.LBB0_8:
	vmulsd	(%r8), %xmm2, %xmm3
	vmulsd	(%rdx), %xmm2, %xmm2
	vcvttsd2si	%xmm2, %rdx
	vaddsd	%xmm0, %xmm3, %xmm2
	andl	$3, %edx
	vsubsd	%xmm2, %xmm1, %xmm1
	vmulsd	%xmm0, %xmm0, %xmm2
	jmpq	*(%rax,%rdx,8)
.LBB0_9:
	movabsq	$.LCPI0_33, %rax
	movabsq	$.LCPI0_36, %r8
	movabsq	$.LCPI0_34, %rdx
	vmulsd	%xmm2, %xmm2, %xmm3
	vmovsd	(%rax), %xmm4
	vmovsd	(%r8), %xmm5
	movabsq	$.LCPI0_35, %rax
	vfmadd213sd	(%rdx), %xmm2, %xmm4
	movabsq	$.LCPI0_37, %rdx
	vfmadd213sd	(%rdx), %xmm2, %xmm5
	vmulsd	%xmm3, %xmm3, %xmm3
	vfmadd213sd	(%rax), %xmm2, %xmm4
	movabsq	$.LCPI0_38, %rax
	vfmadd213sd	(%rax), %xmm2, %xmm5
	movabsq	$.LCPI0_17, %rax
	vfmadd213sd	(%rax), %xmm3, %xmm5
	movabsq	$.LCPI0_39, %rax
	vfmsub213sd	(%rax), %xmm0, %xmm1
	vfmadd231sd	%xmm4, %xmm2, %xmm5
	vfmsub231sd	%xmm5, %xmm2, %xmm1
	xorl	%eax, %eax
	vmovsd	%xmm1, (%rcx)
	retq
.LBB0_11:
	movabsq	$.LCPI0_19, %rax
	movabsq	$.LCPI0_22, %r8
	movabsq	$.LCPI0_20, %rdx
	vmulsd	%xmm2, %xmm2, %xmm3
	vmovsd	(%rax), %xmm4
	vmovsd	(%r8), %xmm5
	movabsq	$.LCPI0_21, %rax
	vfmadd213sd	(%rdx), %xmm2, %xmm4
	movabsq	$.LCPI0_23, %rdx
	vfmadd213sd	(%rdx), %xmm2, %xmm5
	vmulsd	%xmm3, %xmm3, %xmm3
	vfmadd213sd	(%rax), %xmm2, %xmm4
	movabsq	$.LCPI0_24, %rax
	vfmadd213sd	(%rax), %xmm2, %xmm5
	movabsq	$.LCPI0_25, %rax
	vfmadd213sd	(%rax), %xmm3, %xmm5
	movabsq	$.LCPI0_26, %rax
	vfmadd213sd	(%rax), %xmm0, %xmm1
	vfmadd231sd	%xmm4, %xmm2, %xmm5
	vfmadd231sd	%xmm5, %xmm2, %xmm1
	xorl	%eax, %eax
	vmovsd	%xmm1, (%rcx)
	retq
.LBB0_12:
	movabsq	$.LCPI0_12, %rax
	movabsq	$.LCPI0_13, %r8
	movabsq	$.LCPI0_17, %rdx
	vmulsd	%xmm0, %xmm2, %xmm4
	vmovsd	(%rax), %xmm3
	movabsq	$.LCPI0_14, %rax
	vmulsd	(%rdx), %xmm1, %xmm5
	vaddsd	%xmm0, %xmm1, %xmm1
	vfmadd213sd	(%r8), %xmm2, %xmm3
	vfmadd213sd	(%rax), %xmm2, %xmm3
	movabsq	$.LCPI0_15, %rax
	vfmadd213sd	(%rax), %xmm2, %xmm3
	movabsq	$.LCPI0_16, %rax
	vfmadd213sd	(%rax), %xmm2, %xmm3
	movabsq	$.LCPI0_18, %rax
	vfmadd231sd	(%rax), %xmm4, %xmm1
	vfmadd231sd	%xmm3, %xmm4, %xmm5
	vfmadd231sd	%xmm5, %xmm2, %xmm1
	xorl	%eax, %eax
	vmovsd	%xmm1, (%rcx)
	retq
.LBB0_10:
	movabsq	$.LCPI0_27, %rax
	movabsq	$.LCPI0_28, %r8
	vmulsd	%xmm0, %xmm2, %xmm4
	movabsq	$.LCPI0_32, %rdx
	vmovsd	(%rax), %xmm3
	movabsq	$.LCPI0_29, %rax
	vfmadd213sd	(%r8), %xmm2, %xmm3
	vfmadd213sd	(%rax), %xmm2, %xmm3
	movabsq	$.LCPI0_30, %rax
	vfmadd213sd	(%rax), %xmm2, %xmm3
	movabsq	$.LCPI0_31, %rax
	vfmadd213sd	(%rax), %xmm2, %xmm3
	movabsq	$.LCPI0_25, %rax
	vmulsd	%xmm4, %xmm3, %xmm3
	vfmadd231sd	(%rax), %xmm1, %xmm3
	vaddsd	%xmm1, %xmm0, %xmm1
	vfnmadd231sd	(%rdx), %xmm4, %xmm1
	vfmsub231sd	%xmm3, %xmm2, %xmm1
	xorl	%eax, %eax
	vmovsd	%xmm1, (%rcx)
	retq
.Lfunc_end0:
	.size	_ZN7detmath6_build12_3clocals_3e4dcosB2v8B62c8tJTIeFIjxB2IKSgI4CrvQClYb5wBbdC9XqICn1Wk1gKBbBVCMlH7CIJgA_3dEd, .Lfunc_end0-_ZN7detmath6_build12_3clocals_3e4dcosB2v8B62c8tJTIeFIjxB2IKSgI4CrvQClYb5wBbdC9XqICn1Wk1gKBbBVCMlH7CIJgA_3dEd
	.section	.rodata,"a",@progbits
	.p2align	3, 0x0
.LJTI0_0:
	.quad	.LBB0_9
	.quad	.LBB0_10
	.quad	.LBB0_11
	.quad	.LBB0_12

	.section	.ltext,"axl",@progbits
	.globl	_ZN7cpython7detmath6_build12_3clocals_3e4dcosB2v8B62c8tJTIeFIjxB2IKSgI4CrvQClYb5wBbdC9XqICn1Wk1gKBbBVCMlH7CIJgA_3dEd
	.p2align	4
	.type	_ZN7cpython7detmath6_build12_3clocals_3e4dcosB2v8B62c8tJTIeFIjxB2IKSgI4CrvQClYb5wBbdC9XqICn1Wk1gKBbBVCMlH7CIJgA_3dEd,@function
_ZN7cpython7detmath6_build12_3clocals_3e4dcosB2v8B62c8tJTIeFIjxB2IKSgI4CrvQClYb5wBbdC9XqICn1Wk1gKBbBVCMlH7CIJgA_3dEd:
	.cfi_startproc
	pushq	%rsi
	.cfi_def_cfa_offset 16
	pushq	%rdi
	.cfi_def_cfa_offset 24
	subq	$88, %rsp
	vmovaps	%xmm6, 64(%rsp)
	.cfi_def_cfa_offset 112
	.cfi_offset %rdi, -24
	.cfi_offset %rsi, -16
	.cfi_offset %xmm6, -48
	leaq	56(%rsp), %rax
	movq	%rdx, %rcx
	movabsq	$".const._build.<locals>.dcos", %rdx
	movl	$1, %r8d
	movl	$1, %r9d
	movq	%rax, 32(%rsp)
	movabsq	$PyArg_UnpackTuple, %rax
	callq	*%rax
	testl	%eax, %eax
	je	.LBB1_1
	movabsq	$_ZN08NumbaEnv7detmath6_build12_3clocals_3e4dcosB2v8B62c8tJTIeFIjxB2IKSgI4CrvQClYb5wBbdC9XqICn1Wk1gKBbBVCMlH7CIJgA_3dEd, %rax
	cmpq	$0, (%rax)
	je	.LBB1_4
	movq	56(%rsp), %rcx
	movabsq	$PyNumber_Float, %rax
	callq	*%rax
	movabsq	$PyFloat_AsDouble, %rdi
	movq	%rax, %rsi
	movq	%rsi, %rcx
	callq	*%rdi
	movabsq	$Py_DecRef, %rax
	movq	%rsi, %rcx
	vmovaps	%xmm0, %xmm6
	callq	*%rax
	movabsq	$PyErr_Occurred, %rax
	callq	*%rax
	testq	%rax, %rax
	jne	.LBB1_1
	movabsq	$PyEval_SaveThread, %rax
	callq	*%rax
	movq	%rax, %rdi
	movabsq	$_ZN7detmath6_build12_3clocals_3e4dcosB2v8B62c8tJTIeFIjxB2IKSgI4CrvQClYb5wBbdC9XqICn1Wk1gKBbBVCMlH7CIJgA_3dEd, %rax
	leaq	48(%rsp), %rcx
	vmovaps	%xmm6, %xmm2
	movq	$0, 48(%rsp)
	callq	*%rax
	vmovsd	48(%rsp), %xmm6
	movl	%eax, %esi
	movabsq	$PyEval_RestoreThread, %rax
	movq	%rdi, %rcx
	callq	*%rax
	testl	%esi, %esi
	jne	.LBB1_8
	movabsq	$PyFloat_FromDouble, %rax
	vmovaps	%xmm6, %xmm0
	callq	*%rax
.LBB1_2:
	vmovaps	64(%rsp), %xmm6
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
	movabsq	$".const.missing Environment: _ZN08NumbaEnv7detmath6_build12_3clocals_3e4dcosB2v8B62c8tJTIeFIjxB2IKSgI4CrvQClYb5wBbdC9XqICn1Wk1gKBbBVCMlH7CIJgA_3dEd", %rdx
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
	.size	_ZN7cpython7detmath6_build12_3clocals_3e4dcosB2v8B62c8tJTIeFIjxB2IKSgI4CrvQClYb5wBbdC9XqICn1Wk1gKBbBVCMlH7CIJgA_3dEd, .Lfunc_end1-_ZN7cpython7detmath6_build12_3clocals_3e4dcosB2v8B62c8tJTIeFIjxB2IKSgI4CrvQClYb5wBbdC9XqICn1Wk1gKBbBVCMlH7CIJgA_3dEd
	.cfi_endproc

	.globl	cfunc._ZN7detmath6_build12_3clocals_3e4dcosB2v8B62c8tJTIeFIjxB2IKSgI4CrvQClYb5wBbdC9XqICn1Wk1gKBbBVCMlH7CIJgA_3dEd
	.p2align	4
	.type	cfunc._ZN7detmath6_build12_3clocals_3e4dcosB2v8B62c8tJTIeFIjxB2IKSgI4CrvQClYb5wBbdC9XqICn1Wk1gKBbBVCMlH7CIJgA_3dEd,@function
cfunc._ZN7detmath6_build12_3clocals_3e4dcosB2v8B62c8tJTIeFIjxB2IKSgI4CrvQClYb5wBbdC9XqICn1Wk1gKBbBVCMlH7CIJgA_3dEd:
	.cfi_startproc
	pushq	%rsi
	.cfi_def_cfa_offset 16
	subq	$64, %rsp
	vmovaps	%xmm6, 48(%rsp)
	.cfi_def_cfa_offset 80
	.cfi_offset %rsi, -16
	.cfi_offset %xmm6, -32
	movabsq	$_ZN7detmath6_build12_3clocals_3e4dcosB2v8B62c8tJTIeFIjxB2IKSgI4CrvQClYb5wBbdC9XqICn1Wk1gKBbBVCMlH7CIJgA_3dEd, %rax
	leaq	40(%rsp), %rcx
	vmovaps	%xmm0, %xmm2
	movq	$0, 40(%rsp)
	callq	*%rax
	vmovsd	40(%rsp), %xmm0
	movl	$0, 36(%rsp)
	testl	%eax, %eax
	jne	.LBB2_1
	vmovaps	48(%rsp), %xmm6
	addq	$64, %rsp
	popq	%rsi
	retq
.LBB2_1:
	movabsq	$numba_gil_ensure, %rdx
	leaq	36(%rsp), %rcx
	vmovaps	%xmm0, %xmm6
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
	vmovaps	%xmm6, %xmm0
	vmovaps	48(%rsp), %xmm6
	addq	$64, %rsp
	popq	%rsi
	retq
.LBB2_2:
	movabsq	$PyErr_Clear, %rax
	callq	*%rax
.Lfunc_end2:
	.size	cfunc._ZN7detmath6_build12_3clocals_3e4dcosB2v8B62c8tJTIeFIjxB2IKSgI4CrvQClYb5wBbdC9XqICn1Wk1gKBbBVCMlH7CIJgA_3dEd, .Lfunc_end2-cfunc._ZN7detmath6_build12_3clocals_3e4dcosB2v8B62c8tJTIeFIjxB2IKSgI4CrvQClYb5wBbdC9XqICn1Wk1gKBbBVCMlH7CIJgA_3dEd
	.cfi_endproc

	.type	".const._build.<locals>.dcos",@object
	.section	.lrodata,"al",@progbits
	.p2align	4, 0x0
".const._build.<locals>.dcos":
	.asciz	"_build.<locals>.dcos"
	.size	".const._build.<locals>.dcos", 21

	.type	_ZN08NumbaEnv7detmath6_build12_3clocals_3e4dcosB2v8B62c8tJTIeFIjxB2IKSgI4CrvQClYb5wBbdC9XqICn1Wk1gKBbBVCMlH7CIJgA_3dEd,@object
	.comm	_ZN08NumbaEnv7detmath6_build12_3clocals_3e4dcosB2v8B62c8tJTIeFIjxB2IKSgI4CrvQClYb5wBbdC9XqICn1Wk1gKBbBVCMlH7CIJgA_3dEd,8,8
	.type	".const.missing Environment: _ZN08NumbaEnv7detmath6_build12_3clocals_3e4dcosB2v8B62c8tJTIeFIjxB2IKSgI4CrvQClYb5wBbdC9XqICn1Wk1gKBbBVCMlH7CIJgA_3dEd",@object
	.p2align	4, 0x0
".const.missing Environment: _ZN08NumbaEnv7detmath6_build12_3clocals_3e4dcosB2v8B62c8tJTIeFIjxB2IKSgI4CrvQClYb5wBbdC9XqICn1Wk1gKBbBVCMlH7CIJgA_3dEd":
	.asciz	"missing Environment: _ZN08NumbaEnv7detmath6_build12_3clocals_3e4dcosB2v8B62c8tJTIeFIjxB2IKSgI4CrvQClYb5wBbdC9XqICn1Wk1gKBbBVCMlH7CIJgA_3dEd"
	.size	".const.missing Environment: _ZN08NumbaEnv7detmath6_build12_3clocals_3e4dcosB2v8B62c8tJTIeFIjxB2IKSgI4CrvQClYb5wBbdC9XqICn1Wk1gKBbBVCMlH7CIJgA_3dEd", 140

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

	.type	_ZN08NumbaEnv7detmath6_build12_3clocals_3e8rem_pio2B2v9B62c8tJTIeFIjxB2IKSgI4CrvQClYb5wBbdC9XqICn1Wk1gKBbBVCMlH7CIJgA_3dEd,@object
	.comm	_ZN08NumbaEnv7detmath6_build12_3clocals_3e8rem_pio2B2v9B62c8tJTIeFIjxB2IKSgI4CrvQClYb5wBbdC9XqICn1Wk1gKBbBVCMlH7CIJgA_3dEd,8,8
	.type	_ZN08NumbaEnv5numba7cpython8builtins6ol_int12_3clocals_3e4implB3v10B60c8tJTIeFIjxB2IKSgI4CrvQClYb5wBbdC9XqICn1Wk1gKGLEM1QzMJzALE0AEd,@object
	.comm	_ZN08NumbaEnv5numba7cpython8builtins6ol_int12_3clocals_3e4implB3v10B60c8tJTIeFIjxB2IKSgI4CrvQClYb5wBbdC9XqICn1Wk1gKGLEM1QzMJzALE0AEd,8,8
	.type	_ZN08NumbaEnv7detmath6_build12_3clocals_3e4exp2B3v11B62c8tJTIeFIjxB2IKSgI4CrvQClYb5wBbdC9XqICn1Wk1gKBbBVCMlH7CIJgA_3dEd,@object
	.comm	_ZN08NumbaEnv7detmath6_build12_3clocals_3e4exp2B3v11B62c8tJTIeFIjxB2IKSgI4CrvQClYb5wBbdC9XqICn1Wk1gKBbBVCMlH7CIJgA_3dEd,8,8
	.type	_ZN08NumbaEnv5numba7cpython7numbers11scalar_view12_3clocals_3e4implB3v12B60c8tJTIeFIjxB2IKSgI4CrvQClYb5wBbdC9XqICn1Wk1gKGLEM1QzMJzALE0AEd16class_28int64_29,@object
	.comm	_ZN08NumbaEnv5numba7cpython7numbers11scalar_view12_3clocals_3e4implB3v12B60c8tJTIeFIjxB2IKSgI4CrvQClYb5wBbdC9XqICn1Wk1gKGLEM1QzMJzALE0AEd16class_28int64_29,8,8
	.type	_ZN08NumbaEnv7detmath6_k_cosB3v13B62c8tJTIeFIjxB2IKSgI4CrvQClYb5wBbdC9XqICn1Wk1gKBbBVCMlH7CIJgA_3dEdd,@object
	.comm	_ZN08NumbaEnv7detmath6_k_cosB3v13B62c8tJTIeFIjxB2IKSgI4CrvQClYb5wBbdC9XqICn1Wk1gKBbBVCMlH7CIJgA_3dEdd,8,8
	.type	_ZN08NumbaEnv7detmath6_k_sinB3v14B62c8tJTIeFIjxB2IKSgI4CrvQClYb5wBbdC9XqICn1Wk1gKBbBVCMlH7CIJgA_3dEdd,@object
	.comm	_ZN08NumbaEnv7detmath6_k_sinB3v14B62c8tJTIeFIjxB2IKSgI4CrvQClYb5wBbdC9XqICn1Wk1gKBbBVCMlH7CIJgA_3dEdd,8,8
	.section	".note.GNU-stack","",@progbits
