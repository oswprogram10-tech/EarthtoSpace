	.file	"<string>"
	.section	.ltext,"axl",@progbits
	.globl	_ZN7detmath21platform_cos_array_nbB3v15B40c8tJTIeFIjxB2IKSgI4CrvQClQZ6FcpCShpgEU0AE5ArrayIdLi1E1C7mutable7alignedE
	.p2align	4
	.type	_ZN7detmath21platform_cos_array_nbB3v15B40c8tJTIeFIjxB2IKSgI4CrvQClQZ6FcpCShpgEU0AE5ArrayIdLi1E1C7mutable7alignedE,@function
_ZN7detmath21platform_cos_array_nbB3v15B40c8tJTIeFIjxB2IKSgI4CrvQClQZ6FcpCShpgEU0AE5ArrayIdLi1E1C7mutable7alignedE:
	.cfi_startproc
	pushq	%r15
	.cfi_def_cfa_offset 16
	pushq	%r14
	.cfi_def_cfa_offset 24
	pushq	%r13
	.cfi_def_cfa_offset 32
	pushq	%r12
	.cfi_def_cfa_offset 40
	pushq	%rsi
	.cfi_def_cfa_offset 48
	pushq	%rdi
	.cfi_def_cfa_offset 56
	pushq	%rbp
	.cfi_def_cfa_offset 64
	pushq	%rbx
	.cfi_def_cfa_offset 72
	subq	$104, %rsp
	vmovaps	%xmm7, 80(%rsp)
	vmovaps	%xmm6, 64(%rsp)
	.cfi_def_cfa_offset 176
	.cfi_offset %rbx, -72
	.cfi_offset %rbp, -64
	.cfi_offset %rdi, -56
	.cfi_offset %rsi, -48
	.cfi_offset %r12, -40
	.cfi_offset %r13, -32
	.cfi_offset %r14, -24
	.cfi_offset %r15, -16
	.cfi_offset %xmm6, -112
	.cfi_offset %xmm7, -96
	movq	232(%rsp), %r12
	movabsq	$NRT_incref, %rax
	movq	%rcx, %rbx
	movq	%r8, %rcx
	movq	%r8, %rdi
	movq	%rdx, %r15
	callq	*%rax
	testq	%r12, %r12
	js	.LBB0_1
	movabsq	$1152921504606846972, %rsi
	leaq	3(%rsi), %rax
	cmpq	%rax, %r12
	ja	.LBB0_3
	leaq	(,%r12,8), %r14
	movabsq	$NRT_MemInfo_alloc_aligned, %rax
	movl	$32, %edx
	movq	%r14, %rcx
	callq	*%rax
	testq	%rax, %rax
	je	.LBB0_5
	movq	24(%rax), %r15
	movq	%rax, 56(%rsp)
	testq	%r12, %r12
	je	.LBB0_19
	movq	224(%rsp), %r13
	xorl	%ebp, %ebp
	movq	%rbx, 40(%rsp)
	cmpq	$4, %r12
	jb	.LBB0_13
	movq	%r15, %rax
	subq	%r13, %rax
	cmpq	$32, %rax
	jb	.LBB0_13
	movabsq	$9223372036854775776, %rax
	movq	%rsi, %rbp
	andq	%r12, %rbp
	movabsq	$cos, %rbx
	xorl	%esi, %esi
	andq	%rax, %r14
	.p2align	4
.LBB0_11:
	vmovsd	8(%r13,%rsi), %xmm0
	vmovsd	(%r13,%rsi), %xmm6
	callq	*%rbx
	vmovaps	%xmm0, %xmm7
	vmovaps	%xmm6, %xmm0
	callq	*%rbx
	vmovlhps	%xmm7, %xmm0, %xmm7
	vmovsd	24(%r13,%rsi), %xmm0
	callq	*%rbx
	vmovaps	%xmm0, %xmm6
	vmovsd	16(%r13,%rsi), %xmm0
	callq	*%rbx
	vmovlhps	%xmm6, %xmm0, %xmm0
	vmovups	%xmm7, (%r15,%rsi)
	vmovups	%xmm0, 16(%r15,%rsi)
	addq	$32, %rsi
	cmpq	%rsi, %r14
	jne	.LBB0_11
	movq	40(%rsp), %rbx
	cmpq	%rbp, %r12
	je	.LBB0_19
.LBB0_13:
	movl	%r12d, %esi
	subl	%ebp, %esi
	movq	%rdi, 48(%rsp)
	movq	%rbp, %r14
	andl	$7, %esi
	je	.LBB0_16
	movabsq	$cos, %rbx
	movq	%rbp, %r14
	.p2align	4
.LBB0_15:
	movq	%r14, %rdi
	vmovsd	(%r13,%rdi,8), %xmm0
	incq	%r14
	callq	*%rbx
	decq	%rsi
	vmovsd	%xmm0, (%r15,%rdi,8)
	jne	.LBB0_15
.LBB0_16:
	movq	48(%rsp), %rdi
	movq	40(%rsp), %rbx
	subq	%r12, %rbp
	cmpq	$-8, %rbp
	ja	.LBB0_19
	movabsq	$cos, %rbp
	.p2align	4
.LBB0_18:
	vmovsd	(%r13,%r14,8), %xmm0
	callq	*%rbp
	vmovsd	%xmm0, (%r15,%r14,8)
	vmovsd	8(%r13,%r14,8), %xmm0
	callq	*%rbp
	vmovsd	%xmm0, 8(%r15,%r14,8)
	vmovsd	16(%r13,%r14,8), %xmm0
	callq	*%rbp
	vmovsd	%xmm0, 16(%r15,%r14,8)
	vmovsd	24(%r13,%r14,8), %xmm0
	callq	*%rbp
	vmovsd	%xmm0, 24(%r15,%r14,8)
	vmovsd	32(%r13,%r14,8), %xmm0
	callq	*%rbp
	vmovsd	%xmm0, 32(%r15,%r14,8)
	vmovsd	40(%r13,%r14,8), %xmm0
	callq	*%rbp
	vmovsd	%xmm0, 40(%r15,%r14,8)
	vmovsd	48(%r13,%r14,8), %xmm0
	callq	*%rbp
	vmovsd	%xmm0, 48(%r15,%r14,8)
	leaq	8(%r14), %rsi
	vmovsd	56(%r13,%r14,8), %xmm0
	callq	*%rbp
	vmovsd	%xmm0, 56(%r15,%r14,8)
	movq	%rsi, %r14
	cmpq	%rsi, %r12
	jne	.LBB0_18
.LBB0_19:
	movq	56(%rsp), %rax
	movq	%rdi, %rcx
	movq	%rax, (%rbx)
	movabsq	$NRT_decref, %rax
	movq	$0, 8(%rbx)
	movq	%r12, 16(%rbx)
	movq	$8, 24(%rbx)
	movq	%r15, 32(%rbx)
	movq	%r12, 40(%rbx)
	movq	$8, 48(%rbx)
	callq	*%rax
	xorl	%eax, %eax
.LBB0_20:
	vmovaps	64(%rsp), %xmm6
	vmovaps	80(%rsp), %xmm7
	addq	$104, %rsp
	popq	%rbx
	popq	%rbp
	popq	%rdi
	popq	%rsi
	popq	%r12
	popq	%r13
	popq	%r14
	popq	%r15
	retq
.LBB0_1:
	movabsq	$.const.picklebuf.331b8563bdb9dac81b38422273052c486fc1706b, %rax
	jmp	.LBB0_6
.LBB0_3:
	movabsq	$.const.picklebuf.58e14eccb507b1e0206981740223e685cb8c3c57, %rax
	jmp	.LBB0_6
.LBB0_5:
	movabsq	$.const.picklebuf.ba289d81f05c7020f3477c15734804df65abe209, %rax
.LBB0_6:
	movq	%rax, (%r15)
	movl	$1, %eax
	jmp	.LBB0_20
.Lfunc_end0:
	.size	_ZN7detmath21platform_cos_array_nbB3v15B40c8tJTIeFIjxB2IKSgI4CrvQClQZ6FcpCShpgEU0AE5ArrayIdLi1E1C7mutable7alignedE, .Lfunc_end0-_ZN7detmath21platform_cos_array_nbB3v15B40c8tJTIeFIjxB2IKSgI4CrvQClQZ6FcpCShpgEU0AE5ArrayIdLi1E1C7mutable7alignedE
	.cfi_endproc

	.globl	_ZN7cpython7detmath21platform_cos_array_nbB3v15B40c8tJTIeFIjxB2IKSgI4CrvQClQZ6FcpCShpgEU0AE5ArrayIdLi1E1C7mutable7alignedE
	.p2align	4
	.type	_ZN7cpython7detmath21platform_cos_array_nbB3v15B40c8tJTIeFIjxB2IKSgI4CrvQClQZ6FcpCShpgEU0AE5ArrayIdLi1E1C7mutable7alignedE,@function
_ZN7cpython7detmath21platform_cos_array_nbB3v15B40c8tJTIeFIjxB2IKSgI4CrvQClQZ6FcpCShpgEU0AE5ArrayIdLi1E1C7mutable7alignedE:
	.cfi_startproc
	pushq	%r15
	.cfi_def_cfa_offset 16
	pushq	%r14
	.cfi_def_cfa_offset 24
	pushq	%r13
	.cfi_def_cfa_offset 32
	pushq	%r12
	.cfi_def_cfa_offset 40
	pushq	%rsi
	.cfi_def_cfa_offset 48
	pushq	%rdi
	.cfi_def_cfa_offset 56
	pushq	%rbp
	.cfi_def_cfa_offset 64
	pushq	%rbx
	.cfi_def_cfa_offset 72
	subq	$328, %rsp
	vmovaps	%xmm6, 304(%rsp)
	.cfi_def_cfa_offset 400
	.cfi_offset %rbx, -72
	.cfi_offset %rbp, -64
	.cfi_offset %rdi, -56
	.cfi_offset %rsi, -48
	.cfi_offset %r12, -40
	.cfi_offset %r13, -32
	.cfi_offset %r14, -24
	.cfi_offset %r15, -16
	.cfi_offset %xmm6, -96
	leaq	120(%rsp), %rax
	movq	%rdx, %rcx
	movabsq	$.const.platform_cos_array_nb, %rdx
	movl	$1, %r8d
	movl	$1, %r9d
	movq	%rax, 32(%rsp)
	movabsq	$PyArg_UnpackTuple, %rax
	callq	*%rax
	movq	$0, 80(%rsp)
	testl	%eax, %eax
	je	.LBB1_1
	movabsq	$_ZN08NumbaEnv7detmath21platform_cos_array_nbB3v15B40c8tJTIeFIjxB2IKSgI4CrvQClQZ6FcpCShpgEU0AE5ArrayIdLi1E1C7mutable7alignedE, %rax
	movq	(%rax), %r15
	testq	%r15, %r15
	je	.LBB1_4
	movq	120(%rsp), %rcx
	movabsq	$NRT_adapt_ndarray_from_python, %rax
	leaq	240(%rsp), %rdx
	vxorps	%xmm0, %xmm0, %xmm0
	vmovups	%ymm0, 240(%rsp)
	vmovups	%ymm0, 264(%rsp)
	vzeroupper
	callq	*%rax
	testl	%eax, %eax
	jne	.LBB1_8
	cmpq	$8, 264(%rsp)
	jne	.LBB1_8
	vmovaps	272(%rsp), %xmm6
	movq	240(%rsp), %rbx
	movabsq	$PyEval_SaveThread, %rax
	callq	*%rax
	movq	%rax, %r14
	movabsq	$_ZN7detmath21platform_cos_array_nbB3v15B40c8tJTIeFIjxB2IKSgI4CrvQClQZ6FcpCShpgEU0AE5ArrayIdLi1E1C7mutable7alignedE, %rax
	leaq	128(%rsp), %rcx
	leaq	80(%rsp), %rdx
	vxorps	%xmm0, %xmm0, %xmm0
	vmovups	%ymm0, 128(%rsp)
	vmovups	%ymm0, 152(%rsp)
	movq	%rbx, %r8
	vmovups	%xmm6, 48(%rsp)
	vzeroupper
	callq	*%rax
	movq	152(%rsp), %rdx
	movq	160(%rsp), %rcx
	movq	80(%rsp), %rdi
	movq	128(%rsp), %rsi
	movq	136(%rsp), %r12
	movq	144(%rsp), %r13
	movl	%eax, %ebp
	movabsq	$PyEval_RestoreThread, %rax
	movq	%rdx, 112(%rsp)
	movq	%rcx, 104(%rsp)
	movq	168(%rsp), %rdx
	movq	176(%rsp), %rcx
	movq	%rcx, 88(%rsp)
	movq	%r14, %rcx
	movq	%rdx, 96(%rsp)
	callq	*%rax
	movabsq	$NRT_decref, %r14
	movq	%rbx, %rcx
	callq	*%r14
	testl	%ebp, %ebp
	jne	.LBB1_14
	movq	24(%r15), %rcx
	testq	%rcx, %rcx
	je	.LBB1_12
	movabsq	$PyList_GetItem, %rax
	xorl	%edx, %edx
	callq	*%rax
	movq	%rax, %rdi
	jmp	.LBB1_13
.LBB1_12:
	movabsq	$PyExc_RuntimeError, %rcx
	movabsq	$".const.`env.consts` is NULL in `read_const`", %rdx
	movabsq	$PyErr_SetString, %rax
	callq	*%rax
	xorl	%edi, %edi
.LBB1_13:
	movabsq	$.const.pickledata.dfbcfdd39fcb26f4d0c680954487b8c0b53bb8a3, %rcx
	movabsq	$.const.pickledata.dfbcfdd39fcb26f4d0c680954487b8c0b53bb8a3.sha1, %r8
	movabsq	$numba_unpickle, %rax
	movl	$32, %edx
	callq	*%rax
	movq	112(%rsp), %rcx
	movq	104(%rsp), %rdx
	movq	96(%rsp), %r10
	movq	%rsi, 184(%rsp)
	movq	%r12, 192(%rsp)
	movq	%r13, 200(%rsp)
	movl	$1, %r8d
	movl	$1, %r9d
	movq	%rdi, 32(%rsp)
	movq	%rcx, 208(%rsp)
	movq	%rdx, 216(%rsp)
	movq	88(%rsp), %rdx
	movq	%r10, 224(%rsp)
	movabsq	$NRT_adapt_ndarray_to_python_acqref, %r10
	leaq	184(%rsp), %rcx
	movq	%rdx, 232(%rsp)
	movq	%rax, %rdx
	callq	*%r10
	movq	%rsi, %rcx
	movq	%rax, %rdi
	callq	*%r14
.LBB1_2:
	vmovaps	304(%rsp), %xmm6
	movq	%rdi, %rax
	addq	$328, %rsp
	popq	%rbx
	popq	%rbp
	popq	%rdi
	popq	%rsi
	popq	%r12
	popq	%r13
	popq	%r14
	popq	%r15
	retq
.LBB1_14:
	movabsq	$PyErr_Clear, %rax
	callq	*%rax
	movl	8(%rdi), %edx
	movq	(%rdi), %rcx
	cmpl	$0, 32(%rdi)
	jle	.LBB1_17
	movslq	%edx, %rdx
	movabsq	$PyBytes_FromStringAndSize, %rax
	callq	*%rax
	movq	16(%rdi), %rcx
	movq	%rax, %rsi
	callq	*24(%rdi)
	testq	%rax, %rax
	je	.LBB1_16
	movabsq	$numba_runtime_build_excinfo_struct, %r8
	movq	%rsi, %rcx
	movq	%rax, %rdx
	callq	*%r8
	movabsq	$NRT_Free, %rbx
	movq	%rdi, %rcx
	movq	%rax, %rsi
	callq	*%rbx
	jmp	.LBB1_18
.LBB1_4:
	movabsq	$PyExc_RuntimeError, %rcx
	movabsq	$".const.missing Environment: _ZN08NumbaEnv7detmath21platform_cos_array_nbB3v15B40c8tJTIeFIjxB2IKSgI4CrvQClQZ6FcpCShpgEU0AE5ArrayIdLi1E1C7mutable7alignedE", %rdx
	jmp	.LBB1_5
.LBB1_8:
	movabsq	$PyExc_TypeError, %rcx
	movabsq	$".const.can't unbox array from PyObject into native value.  The object maybe of a different type", %rdx
.LBB1_5:
	movabsq	$PyErr_SetString, %rax
	callq	*%rax
	jmp	.LBB1_1
.LBB1_17:
	movq	16(%rdi), %r8
	movabsq	$numba_unpickle, %rax
	callq	*%rax
	movq	%rax, %rsi
.LBB1_18:
	testq	%rsi, %rsi
	je	.LBB1_1
	movabsq	$numba_do_raise, %rax
	movq	%rsi, %rcx
	callq	*%rax
.LBB1_1:
	xorl	%edi, %edi
	jmp	.LBB1_2
.LBB1_16:
	movabsq	$PyExc_RuntimeError, %rcx
	movabsq	$".const.Error creating Python tuple from runtime exception arguments", %rdx
	jmp	.LBB1_5
.Lfunc_end1:
	.size	_ZN7cpython7detmath21platform_cos_array_nbB3v15B40c8tJTIeFIjxB2IKSgI4CrvQClQZ6FcpCShpgEU0AE5ArrayIdLi1E1C7mutable7alignedE, .Lfunc_end1-_ZN7cpython7detmath21platform_cos_array_nbB3v15B40c8tJTIeFIjxB2IKSgI4CrvQClQZ6FcpCShpgEU0AE5ArrayIdLi1E1C7mutable7alignedE
	.cfi_endproc

	.globl	cfunc._ZN7detmath21platform_cos_array_nbB3v15B40c8tJTIeFIjxB2IKSgI4CrvQClQZ6FcpCShpgEU0AE5ArrayIdLi1E1C7mutable7alignedE
	.p2align	4
	.type	cfunc._ZN7detmath21platform_cos_array_nbB3v15B40c8tJTIeFIjxB2IKSgI4CrvQClQZ6FcpCShpgEU0AE5ArrayIdLi1E1C7mutable7alignedE,@function
cfunc._ZN7detmath21platform_cos_array_nbB3v15B40c8tJTIeFIjxB2IKSgI4CrvQClQZ6FcpCShpgEU0AE5ArrayIdLi1E1C7mutable7alignedE:
	.cfi_startproc
	pushq	%r15
	.cfi_def_cfa_offset 16
	pushq	%r14
	.cfi_def_cfa_offset 24
	pushq	%r13
	.cfi_def_cfa_offset 32
	pushq	%r12
	.cfi_def_cfa_offset 40
	pushq	%rsi
	.cfi_def_cfa_offset 48
	pushq	%rdi
	.cfi_def_cfa_offset 56
	pushq	%rbp
	.cfi_def_cfa_offset 64
	pushq	%rbx
	.cfi_def_cfa_offset 72
	subq	$168, %rsp
	.cfi_def_cfa_offset 240
	.cfi_offset %rbx, -72
	.cfi_offset %rbp, -64
	.cfi_offset %rdi, -56
	.cfi_offset %rsi, -48
	.cfi_offset %r12, -40
	.cfi_offset %r13, -32
	.cfi_offset %r14, -24
	.cfi_offset %r15, -16
	vmovups	280(%rsp), %xmm0
	movq	%rdx, %r8
	movq	%rcx, %rsi
	movabsq	$_ZN7detmath21platform_cos_array_nbB3v15B40c8tJTIeFIjxB2IKSgI4CrvQClQZ6FcpCShpgEU0AE5ArrayIdLi1E1C7mutable7alignedE, %rax
	leaq	112(%rsp), %rcx
	leaq	96(%rsp), %rdx
	vxorps	%xmm1, %xmm1, %xmm1
	vmovups	%ymm1, 136(%rsp)
	vmovups	%ymm1, 112(%rsp)
	movq	$0, 96(%rsp)
	vmovups	%xmm0, 48(%rsp)
	vzeroupper
	callq	*%rax
	movq	96(%rsp), %rdi
	movq	112(%rsp), %rcx
	movq	120(%rsp), %r15
	movq	128(%rsp), %r12
	movq	136(%rsp), %r13
	movq	144(%rsp), %rbp
	movq	152(%rsp), %rbx
	movq	160(%rsp), %r14
	movl	$0, 84(%rsp)
	testl	%eax, %eax
	jne	.LBB2_1
.LBB2_5:
	movq	%rcx, (%rsi)
	movq	%r15, 8(%rsi)
	movq	%r12, 16(%rsi)
	movq	%r13, 24(%rsi)
	movq	%rbp, 32(%rsi)
	movq	%rbx, 40(%rsi)
	movq	%r14, 48(%rsi)
	movq	%rsi, %rax
	addq	$168, %rsp
	popq	%rbx
	popq	%rbp
	popq	%rdi
	popq	%rsi
	popq	%r12
	popq	%r13
	popq	%r14
	popq	%r15
	retq
.LBB2_1:
	movq	%rcx, 104(%rsp)
	movabsq	$numba_gil_ensure, %rax
	leaq	84(%rsp), %rcx
	callq	*%rax
	movabsq	$PyErr_Clear, %rax
	callq	*%rax
	movl	8(%rdi), %edx
	movq	(%rdi), %rcx
	cmpl	$0, 32(%rdi)
	jle	.LBB2_6
	movslq	%edx, %rdx
	movabsq	$PyBytes_FromStringAndSize, %rax
	callq	*%rax
	movq	16(%rdi), %rcx
	movq	%rax, 88(%rsp)
	callq	*24(%rdi)
	testq	%rax, %rax
	je	.LBB2_3
	movq	88(%rsp), %rcx
	movabsq	$numba_runtime_build_excinfo_struct, %r8
	movq	%rax, %rdx
	callq	*%r8
	movq	%rax, 88(%rsp)
	movabsq	$NRT_Free, %rax
	movq	%rdi, %rcx
	callq	*%rax
	movq	88(%rsp), %rcx
	jmp	.LBB2_7
.LBB2_6:
	movq	16(%rdi), %r8
	movabsq	$numba_unpickle, %rax
	callq	*%rax
	movq	%rax, %rcx
.LBB2_7:
	testq	%rcx, %rcx
	je	.LBB2_4
	movabsq	$numba_do_raise, %rax
	callq	*%rax
.LBB2_4:
	movabsq	$".const.<numba.core.cpu.CPUContext>", %rcx
	movabsq	$PyUnicode_FromString, %rax
	callq	*%rax
	movq	%rax, %rdi
	movabsq	$PyErr_WriteUnraisable, %rax
	movq	%rdi, %rcx
	callq	*%rax
	movabsq	$Py_DecRef, %rax
	movq	%rdi, %rcx
	callq	*%rax
	movabsq	$numba_gil_release, %rax
	leaq	84(%rsp), %rcx
	callq	*%rax
	movq	104(%rsp), %rcx
	jmp	.LBB2_5
.LBB2_3:
	movabsq	$PyExc_RuntimeError, %rcx
	movabsq	$".const.Error creating Python tuple from runtime exception arguments.1", %rdx
	movabsq	$PyErr_SetString, %rax
	callq	*%rax
	xorl	%ecx, %ecx
	xorl	%r15d, %r15d
	xorl	%r12d, %r12d
	xorl	%r13d, %r13d
	xorl	%ebp, %ebp
	xorl	%ebx, %ebx
	xorl	%r14d, %r14d
	jmp	.LBB2_5
.Lfunc_end2:
	.size	cfunc._ZN7detmath21platform_cos_array_nbB3v15B40c8tJTIeFIjxB2IKSgI4CrvQClQZ6FcpCShpgEU0AE5ArrayIdLi1E1C7mutable7alignedE, .Lfunc_end2-cfunc._ZN7detmath21platform_cos_array_nbB3v15B40c8tJTIeFIjxB2IKSgI4CrvQClQZ6FcpCShpgEU0AE5ArrayIdLi1E1C7mutable7alignedE
	.cfi_endproc

	.weak	NRT_incref
	.p2align	4
	.type	NRT_incref,@function
NRT_incref:
	testq	%rcx, %rcx
	je	.LBB3_2
	lock		incq	(%rcx)
.LBB3_2:
	retq
.Lfunc_end3:
	.size	NRT_incref, .Lfunc_end3-NRT_incref

	.weak	NRT_decref
	.p2align	4
	.type	NRT_decref,@function
NRT_decref:
	.cfi_startproc
	testq	%rcx, %rcx
	je	.LBB4_2
	#MEMBARRIER
	lock		decq	(%rcx)
	je	.LBB4_3
.LBB4_2:
	retq
.LBB4_3:
	movabsq	$NRT_MemInfo_call_dtor, %rax
	#MEMBARRIER
	rex64 jmpq	*%rax
.Lfunc_end4:
	.size	NRT_decref, .Lfunc_end4-NRT_decref
	.cfi_endproc

	.type	.const.platform_cos_array_nb,@object
	.section	.lrodata,"al",@progbits
	.p2align	4, 0x0
.const.platform_cos_array_nb:
	.asciz	"platform_cos_array_nb"
	.size	.const.platform_cos_array_nb, 22

	.type	_ZN08NumbaEnv7detmath21platform_cos_array_nbB3v15B40c8tJTIeFIjxB2IKSgI4CrvQClQZ6FcpCShpgEU0AE5ArrayIdLi1E1C7mutable7alignedE,@object
	.comm	_ZN08NumbaEnv7detmath21platform_cos_array_nbB3v15B40c8tJTIeFIjxB2IKSgI4CrvQClQZ6FcpCShpgEU0AE5ArrayIdLi1E1C7mutable7alignedE,8,8
	.type	".const.missing Environment: _ZN08NumbaEnv7detmath21platform_cos_array_nbB3v15B40c8tJTIeFIjxB2IKSgI4CrvQClQZ6FcpCShpgEU0AE5ArrayIdLi1E1C7mutable7alignedE",@object
	.p2align	4, 0x0
".const.missing Environment: _ZN08NumbaEnv7detmath21platform_cos_array_nbB3v15B40c8tJTIeFIjxB2IKSgI4CrvQClQZ6FcpCShpgEU0AE5ArrayIdLi1E1C7mutable7alignedE":
	.asciz	"missing Environment: _ZN08NumbaEnv7detmath21platform_cos_array_nbB3v15B40c8tJTIeFIjxB2IKSgI4CrvQClQZ6FcpCShpgEU0AE5ArrayIdLi1E1C7mutable7alignedE"
	.size	".const.missing Environment: _ZN08NumbaEnv7detmath21platform_cos_array_nbB3v15B40c8tJTIeFIjxB2IKSgI4CrvQClQZ6FcpCShpgEU0AE5ArrayIdLi1E1C7mutable7alignedE", 146

	.type	".const.can't unbox array from PyObject into native value.  The object maybe of a different type",@object
	.p2align	4, 0x0
".const.can't unbox array from PyObject into native value.  The object maybe of a different type":
	.asciz	"can't unbox array from PyObject into native value.  The object maybe of a different type"
	.size	".const.can't unbox array from PyObject into native value.  The object maybe of a different type", 89

	.type	".const.`env.consts` is NULL in `read_const`",@object
	.p2align	4, 0x0
".const.`env.consts` is NULL in `read_const`":
	.asciz	"`env.consts` is NULL in `read_const`"
	.size	".const.`env.consts` is NULL in `read_const`", 37

	.type	.const.pickledata.dfbcfdd39fcb26f4d0c680954487b8c0b53bb8a3,@object
	.p2align	4, 0x0
.const.pickledata.dfbcfdd39fcb26f4d0c680954487b8c0b53bb8a3:
	.ascii	"\200\004\225\025\000\000\000\000\000\000\000\214\005numpy\224\214\007ndarray\224\223\224."
	.size	.const.pickledata.dfbcfdd39fcb26f4d0c680954487b8c0b53bb8a3, 32

	.type	.const.pickledata.dfbcfdd39fcb26f4d0c680954487b8c0b53bb8a3.sha1,@object
	.p2align	4, 0x0
.const.pickledata.dfbcfdd39fcb26f4d0c680954487b8c0b53bb8a3.sha1:
	.ascii	"\337\274\375\323\237\313&\364\320\306\200\225D\207\270\300\265;\270\243"
	.size	.const.pickledata.dfbcfdd39fcb26f4d0c680954487b8c0b53bb8a3.sha1, 20

	.type	".const.Error creating Python tuple from runtime exception arguments",@object
	.p2align	4, 0x0
".const.Error creating Python tuple from runtime exception arguments":
	.asciz	"Error creating Python tuple from runtime exception arguments"
	.size	".const.Error creating Python tuple from runtime exception arguments", 61

	.type	".const.Error creating Python tuple from runtime exception arguments.1",@object
	.p2align	4, 0x0
".const.Error creating Python tuple from runtime exception arguments.1":
	.asciz	"Error creating Python tuple from runtime exception arguments"
	.size	".const.Error creating Python tuple from runtime exception arguments.1", 61

	.type	".const.<numba.core.cpu.CPUContext>",@object
	.p2align	4, 0x0
".const.<numba.core.cpu.CPUContext>":
	.asciz	"<numba.core.cpu.CPUContext>"
	.size	".const.<numba.core.cpu.CPUContext>", 28

	.type	_ZN08NumbaEnv5numba2np8arrayobj11ol_np_empty12_3clocals_3e4implB3v16B42c8tJTIeFIjxB2IKSgI4CrvQClcaMQ5hEEUSJJgA_3dEx48omitted_28default_3d_3cclass_20_27float_27_3e_29,@object
	.comm	_ZN08NumbaEnv5numba2np8arrayobj11ol_np_empty12_3clocals_3e4implB3v16B42c8tJTIeFIjxB2IKSgI4CrvQClcaMQ5hEEUSJJgA_3dEx48omitted_28default_3d_3cclass_20_27float_27_3e_29,8,8
	.type	.const.pickledata.331b8563bdb9dac81b38422273052c486fc1706b,@object
	.p2align	4, 0x0
.const.pickledata.331b8563bdb9dac81b38422273052c486fc1706b:
	.ascii	"\200\004\225B\000\000\000\000\000\000\000\214\bbuiltins\224\214\nValueError\224\223\224\214\037negative dimensions not allowed\224\205\224N\207\224."
	.size	.const.pickledata.331b8563bdb9dac81b38422273052c486fc1706b, 77

	.type	.const.pickledata.331b8563bdb9dac81b38422273052c486fc1706b.sha1,@object
	.p2align	4, 0x0
.const.pickledata.331b8563bdb9dac81b38422273052c486fc1706b.sha1:
	.ascii	"3\033\205c\275\271\332\310\0338B\"s\005,Ho\301pk"
	.size	.const.pickledata.331b8563bdb9dac81b38422273052c486fc1706b.sha1, 20

	.type	.const.picklebuf.331b8563bdb9dac81b38422273052c486fc1706b,@object
	.p2align	4, 0x0
.const.picklebuf.331b8563bdb9dac81b38422273052c486fc1706b:
	.quad	.const.pickledata.331b8563bdb9dac81b38422273052c486fc1706b
	.long	77
	.zero	4
	.quad	.const.pickledata.331b8563bdb9dac81b38422273052c486fc1706b.sha1
	.quad	0
	.long	0
	.zero	4
	.size	.const.picklebuf.331b8563bdb9dac81b38422273052c486fc1706b, 40

	.type	.const.pickledata.58e14eccb507b1e0206981740223e685cb8c3c57,@object
	.p2align	4, 0x0
.const.pickledata.58e14eccb507b1e0206981740223e685cb8c3c57:
	.ascii	"\200\004\225~\000\000\000\000\000\000\000\214\bbuiltins\224\214\nValueError\224\223\224\214[array is too big; `arr.size * arr.dtype.itemsize` is larger than the maximum possible size.\224\205\224N\207\224."
	.size	.const.pickledata.58e14eccb507b1e0206981740223e685cb8c3c57, 137

	.type	.const.pickledata.58e14eccb507b1e0206981740223e685cb8c3c57.sha1,@object
	.p2align	4, 0x0
.const.pickledata.58e14eccb507b1e0206981740223e685cb8c3c57.sha1:
	.ascii	"X\341N\314\265\007\261\340 i\201t\002#\346\205\313\214<W"
	.size	.const.pickledata.58e14eccb507b1e0206981740223e685cb8c3c57.sha1, 20

	.type	.const.picklebuf.58e14eccb507b1e0206981740223e685cb8c3c57,@object
	.p2align	4, 0x0
.const.picklebuf.58e14eccb507b1e0206981740223e685cb8c3c57:
	.quad	.const.pickledata.58e14eccb507b1e0206981740223e685cb8c3c57
	.long	137
	.zero	4
	.quad	.const.pickledata.58e14eccb507b1e0206981740223e685cb8c3c57.sha1
	.quad	0
	.long	0
	.zero	4
	.size	.const.picklebuf.58e14eccb507b1e0206981740223e685cb8c3c57, 40

	.type	_ZN08NumbaEnv5numba2np8arrayobj15_call_allocatorB3v17B42c8tJTC_2fWQA93W1AaAIYBPIqRBFCjDSZRVAJmaQIAEN29typeref_5b_3cclass_20_27numba4core5types8npytypes14Array_27_3e_5dExj,@object
	.comm	_ZN08NumbaEnv5numba2np8arrayobj15_call_allocatorB3v17B42c8tJTC_2fWQA93W1AaAIYBPIqRBFCjDSZRVAJmaQIAEN29typeref_5b_3cclass_20_27numba4core5types8npytypes14Array_27_3e_5dExj,8,8
	.type	_ZN08NumbaEnv5numba2np8arrayobj18_ol_array_allocate12_3clocals_3e4implB3v18B42c8tJTIeFIjxB2IKSgI4CrvQClcaMQ5hEEUSJJgA_3dEN29typeref_5b_3cclass_20_27numba4core5types8npytypes14Array_27_3e_5dExj,@object
	.comm	_ZN08NumbaEnv5numba2np8arrayobj18_ol_array_allocate12_3clocals_3e4implB3v18B42c8tJTIeFIjxB2IKSgI4CrvQClcaMQ5hEEUSJJgA_3dEN29typeref_5b_3cclass_20_27numba4core5types8npytypes14Array_27_3e_5dExj,8,8
	.type	.const.pickledata.ba289d81f05c7020f3477c15734804df65abe209,@object
	.p2align	4, 0x0
.const.pickledata.ba289d81f05c7020f3477c15734804df65abe209:
	.ascii	"\200\004\225K\000\000\000\000\000\000\000\214\bbuiltins\224\214\013MemoryError\224\223\224\214'Allocation failed (probably too large).\224\205\224N\207\224."
	.size	.const.pickledata.ba289d81f05c7020f3477c15734804df65abe209, 86

	.type	.const.pickledata.ba289d81f05c7020f3477c15734804df65abe209.sha1,@object
	.p2align	4, 0x0
.const.pickledata.ba289d81f05c7020f3477c15734804df65abe209.sha1:
	.ascii	"\272(\235\201\360\\p \363G|\025sH\004\337e\253\342\t"
	.size	.const.pickledata.ba289d81f05c7020f3477c15734804df65abe209.sha1, 20

	.type	.const.picklebuf.ba289d81f05c7020f3477c15734804df65abe209,@object
	.p2align	4, 0x0
.const.picklebuf.ba289d81f05c7020f3477c15734804df65abe209:
	.quad	.const.pickledata.ba289d81f05c7020f3477c15734804df65abe209
	.long	86
	.zero	4
	.quad	.const.pickledata.ba289d81f05c7020f3477c15734804df65abe209.sha1
	.quad	0
	.long	0
	.zero	4
	.size	.const.picklebuf.ba289d81f05c7020f3477c15734804df65abe209, 40

	.section	".note.GNU-stack","",@progbits
