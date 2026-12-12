//! Typed ids and the arenas they index.
//!
//! Layer: shared by every stage. Rules, shapes, nodes, meanings and symbols live in arenas
//! and refer to each other by id; a newtype per arena keeps a `RuleId` from indexing shapes.
//! Invariant: an id only ever indexes the arena that issued it (of the same `World`).

use std::marker::PhantomData;
use std::ops::{Index, IndexMut};

/// An arena index.
pub trait Id: Copy {
    /// The id of slot `i`.
    fn new(i: usize) -> Self;
    /// The slot this id names.
    fn index(self) -> usize;
}

macro_rules! ids {
    ($($(#[$doc:meta])* $name:ident;)*) => {$(
        $(#[$doc])*
        #[derive(Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Debug)]
        pub struct $name(pub u32);
        impl Id for $name {
            #[inline]
            fn new(i: usize) -> Self {
                $name(i as u32)
            }
            #[inline]
            fn index(self) -> usize {
                self.0 as usize
            }
        }
    )*};
}

ids! {
    /// An interned name (`World::syms`).
    SymId;
    /// A parsed node (`World::nodes`).
    NodeId;
    /// A rule (`World::rules`).
    RuleId;
    /// A shape (`World::shapes`).
    ShapeId;
    /// A meaning (`World::meanings`).
    MeaningId;
}

/// A vector indexed by one kind of id.
#[derive(Debug)]
pub struct Arena<I, T> {
    items: Vec<T>,
    _id: PhantomData<fn(I) -> I>,
}

impl<I: Id, T> Arena<I, T> {
    /// Append `t`; returns its id.
    pub fn push(&mut self, t: T) -> I {
        self.items.push(t);
        I::new(self.items.len() - 1)
    }
    /// Number of items.
    pub fn len(&self) -> usize {
        self.items.len()
    }
    /// True when empty.
    pub fn is_empty(&self) -> bool {
        self.items.is_empty()
    }
    /// Items in id order.
    pub fn iter(&self) -> std::slice::Iter<'_, T> {
        self.items.iter()
    }
    /// Items in id order, mutably.
    pub fn iter_mut(&mut self) -> std::slice::IterMut<'_, T> {
        self.items.iter_mut()
    }
    /// `(id, item)` pairs in id order.
    pub fn enumerate(&self) -> impl Iterator<Item = (I, &T)> {
        self.items.iter().enumerate().map(|(i, t)| (I::new(i), t))
    }
}

impl<I, T> Default for Arena<I, T> {
    fn default() -> Self {
        Arena { items: Vec::new(), _id: PhantomData }
    }
}

impl<I: Id, T> Index<I> for Arena<I, T> {
    type Output = T;
    #[inline]
    fn index(&self, i: I) -> &T {
        &self.items[i.index()]
    }
}

impl<I: Id, T> IndexMut<I> for Arena<I, T> {
    #[inline]
    fn index_mut(&mut self, i: I) -> &mut T {
        &mut self.items[i.index()]
    }
}
